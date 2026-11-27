/**
 * GUI 任务单执行器 —— 阶段 3 核心：结构化 steps 的纯前端解释器。
 *
 * 定位：编排层（AgentScope）规划好步骤后，这里按步骤直接操作页面 DOM，
 * **全程零 LLM 调用**——比 PageAgent 的"观察→推理→执行"循环快一个数量级，
 * 且执行路径确定、每步可审计。任一步骤失败时由调用方回退 PageAgent 直连。
 *
 * 目标解析策略（target 字段的三级兜底）：
 * 1. CSS 选择器（target 以 # . [ 开头时）；
 * 2. 输入类控件按 placeholder / aria-label / name 匹配；
 * 3. 可点击控件按可见文字匹配，文字不中再兜底 aria-label / title（纯图标按钮）。
 *
 * Element Plus 适配：fill 走原生 setter + input 事件（v-model 才能收到）；
 * select 先点 .el-select 触发器再点下拉项；upload 用 DataTransfer 注入
 * input[type=file]（同源页面内合法操作）。
 */

const DEFAULT_STEP_DELAY_MS = 300;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function isVisible(el) {
  if (!el) return false;
  const rect = el.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return false;
  const style = getComputedStyle(el);
  return style.visibility !== "hidden" && style.display !== "none";
}

/** 元素的自识别文本：可见文字之外兜底 aria-label / title（纯图标按钮靠它命中）。 */
function selfLabel(el) {
  return (el.getAttribute("aria-label") || el.getAttribute("title") || "").trim();
}

/**
 * 可见文字匹配可点击元素。
 * 匹配优先级：textContent 精确 > textContent 包含 > aria-label/title 精确 > aria-label/title 包含。
 */
function findByText(text) {
  const candidates = document.querySelectorAll(
    'button, a, [role="button"], .el-button, .el-menu-item, .el-tabs__item, .el-radio-button, .el-checkbox-button, .el-dropdown-menu__item, .el-link',
  );
  const needle = String(text || "").trim();
  if (!needle) return null;
  const visible = [...candidates].filter(isVisible);
  return (
    visible.find((el) => el.textContent.trim() === needle) ||
    visible.find((el) => el.textContent.trim().includes(needle)) ||
    visible.find((el) => selfLabel(el) === needle) ||
    visible.find((el) => selfLabel(el).includes(needle)) ||
    null
  );
}

/** 输入类控件匹配：placeholder / aria-label / name / 关联 label 文字。 */
function findInput(target) {
  const needle = String(target || "").trim();
  if (!needle) return null;
  const inputs = [...document.querySelectorAll("input, textarea")].filter(
    (el) => isVisible(el) && el.type !== "file" && el.type !== "hidden",
  );
  return (
    inputs.find((el) => (el.placeholder || "").trim() === needle) ||
    inputs.find((el) => (el.placeholder || "").includes(needle)) ||
    inputs.find((el) => (el.getAttribute("aria-label") || "").includes(needle)) ||
    inputs.find((el) => (el.name || "") === needle) ||
    inputs.find((el) => {
      const label = el.closest(".el-form-item")?.querySelector(".el-form-item__label");
      return label && label.textContent.trim().includes(needle);
    }) ||
    null
  );
}

/**
 * select 步骤的自愈兜底：弱模型常把"值"写进 target（如 target=福山村）。
 * 按「label/placeholder 含 target」→「value 是区域名时取弹窗里第一个区域类选择控件」两级兜底。
 * 返回 null 表示兜底不了（调用方原样抛错）。
 */
function findSelectFallback(target, value) {
  const needle = String(target || "").trim();
  const val = String(value || "").trim();
  const scope = [...document.querySelectorAll(".el-dialog, .el-drawer")].filter(isVisible);
  const inputs = scope.flatMap((host) =>
    [...host.querySelectorAll("input")].filter(
      (el) => isVisible(el) && el.type !== "file" && el.type !== "hidden" && (el.closest(".el-select") || el.closest(".el-cascader")),
    ),
  );
  if (!inputs.length) return null;
  const labelOf = (el) => {
    const label = el.closest(".el-form-item")?.querySelector(".el-form-item__label");
    return (label?.textContent || "").trim();
  };
  // 1) label 或 placeholder 含 target 文字（target 是近似字段名时命中）
  const byLabel = inputs.find((el) => (labelOf(el) || "").includes(needle)) || inputs.find((el) => (el.placeholder || "").includes(needle));
  if (byLabel) return byLabel;
  // 2) 值像区域名（村/镇/乡/旗/县/市/省/苏木/嘎查/社区结尾）→ 取 label 带区域的控件，否则第一个选择控件
  if (/(村|镇|乡|旗|县|市|省|苏木|嘎查|社区)$/.test(val) || /(村|镇|乡|旗|县|市|省|苏木|嘎查|社区)$/.test(needle)) {
    const regionCtl = inputs.find((el) => /(区域|地区|地址|辖区)/.test(labelOf(el) + (el.placeholder || "")));
    return regionCtl || inputs[0] || null;
  }
  return null;
}

/**
 * click 的自愈兜底：弱模型会把"下拉选项文字"当 click 目标（如 click 罕山屯村）。
 * 在打开的树/下拉面板里按全文找可见选项节点；找不到返回 null。
 */
function findOptionNodeByText(text) {
  const needle = String(text || "").trim();
  if (!needle) return null;
  const nodes = document.querySelectorAll(
    ".el-tree-node__content, .el-select-dropdown__item, .el-cascader-node, [role=\"option\"], [role=\"treeitem\"]",
  );
  const visible = [...nodes].filter(isVisible);
  return (
    visible.find((el) => el.textContent.trim() === needle) ||
    visible.find((el) => el.textContent.trim().includes(needle)) ||
    null
  );
}

/** 三级兜底的目标解析。解析失败抛错（调用方据此回退 PageAgent）。 */
function resolveTarget(target, step) {
  const raw = String(target || "").trim();
  if (!raw) throw new Error("步骤缺少 target");
  if (/^[#.[]/.test(raw)) {
    const el = document.querySelector(raw);
    if (el) return el;
    throw new Error(`CSS 选择器未命中：${raw}`);
  }
  const input = findInput(raw);
  if (input) return input;
  const clickable = findByText(raw);
  if (clickable) return clickable;
  const action = String(step?.action || "").toLowerCase();
  // select 步骤专属自愈：模型把值写进 target 时按控件语义兜底定位
  if (action === "select") {
    const healed = findSelectFallback(raw, step.value);
    if (healed) return healed;
  }
  // click 专属自愈：模型把"下拉/树选项文字"写进 target 时直接点选项节点
  if (action === "click") {
    const node = findOptionNodeByText(raw);
    if (node) return node;
  }
  throw new Error(`页面上找不到目标：${raw}`);
}

/** 触发 Vue/Element Plus 能收到的输入事件（原生 setter 绕过 React/Vue 拦截）。 */
function setNativeValue(el, value) {
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
  setter ? setter.call(el, value) : (el.value = value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
}

function fireClick(el) {
  el.scrollIntoView({ block: "center", behavior: "instant" });
  el.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
  el.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
  el.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));
  el.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
  el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
}

/** 下拉面板候选项统一收集：普通 el-select 选项 + el-tree-select 树节点 + 级联节点。 */
function collectDropdownOptions() {
  return [...document.querySelectorAll(".el-select-dropdown__item, .el-tree-node__content, .el-cascader-node")].filter(isVisible);
}

function pickOption(options, value) {
  const want = String(value).trim();
  return (
    options.find((o) => o.textContent.trim() === want) ||
    options.find((o) => o.textContent.trim().includes(want)) ||
    null
  );
}

/**
 * el-select / el-tree-select 下拉选择：点触发器 → 按文字点选项。
 * 树选择（区域代码这类懒加载过滤树）候选项不在普通选项里时，往触发器输入框
 * 写关键词触发 filter-method 的远程搜索（组件自带 250ms 防抖），等结果出来再点。
 */
async function elSelectPick(trigger, value) {
  const selectRoot = trigger.closest(".el-select") || trigger;
  const input = selectRoot.querySelector("input");
  const want = String(value).trim();

  // 点击节点后回读触发器输入框的值确认选中生效；没生效（点了置灰节点/时机太早）就报错，
  // 交给重规划处理——这是"页面执行器报成功但数据没落库"假象的最后一道闸。
  const confirmSelected = async () => {
    await sleep(300);
    // 多选下拉的选中值在 tag 里，单选/树选择在触发器 input.value 里
    const tags = [...selectRoot.querySelectorAll(".el-tag, .el-select__selected-item")]
      .map((t) => t.textContent.trim())
      .join("|");
    if (tags && tags.includes(want)) return true;
    const shown = (input?.value || "").trim();
    if (shown && shown.includes(want)) return true;
    if (!shown && !input) return true; // 无输入框的控件放弃校验
    return false;
  };

  fireClick(selectRoot.querySelector("input, .el-select__wrapper") || selectRoot);
  await sleep(400);

  let target = pickOption(collectDropdownOptions(), want);
  if (target) {
    fireClick(target);
    if (await confirmSelected()) return;
  }

  // 树选择兜底：往输入框灌关键词触发远程过滤，再点匹配节点
  if (input) {
    setNativeValue(input, want);
    await sleep(1100); // 250ms 防抖 + 远程搜索往返
    target = pickOption(collectDropdownOptions(), want);
    if (target) {
      fireClick(target);
      if (await confirmSelected()) return;
    }
  }
  const shown = (input?.value || "").trim();
  throw new Error(
    `选择「${value}」未生效（点击后输入框值为「${shown || "空"}」，可能节点被置灰或下拉未打开）`,
  );
}

/**
 * 附件注入：把会话里持有的 File 对象塞进页面的文件选择 input。
 * 优先找 target 文字附近（同个 .el-upload / 表单项内）的 input[type=file]，
 * 否则取页面上第一个可见文件 input。
 */
function injectFiles(target, files) {
  if (!files || !files.size) throw new Error("没有可注入的会话附件");
  const needle = String(target || "").trim();
  const inputs = [...document.querySelectorAll('input[type="file"]')];
  let input =
    (needle &&
      inputs.find((el) => {
        const host = el.closest(".el-upload, .el-form-item, label, .upload") || el.parentElement;
        return host && host.textContent.includes(needle);
      })) ||
    inputs.find((el) => isVisible(el) || el.closest(".el-upload"));
  if (!input) throw new Error("页面上找不到文件上传 input[type=file]");
  if (input.disabled) throw new Error("文件上传 input 处于禁用状态");
  const dt = new DataTransfer();
  for (const file of files.values()) {
    dt.items.add(file);
  }
  input.files = dt.files;
  input.dispatchEvent(new Event("change", { bubbles: true }));
  return files.size;
}

/** 执行单步。返回给调用方的进度描述字符串。 */
async function runStep(step, ctx) {
  const action = String(step?.action || "").toLowerCase();
  switch (action) {
    case "navigate":
      return "打开目标页面";
    case "wait":
      await sleep(Math.min(Number(step.ms) || 1000, 10000));
      return `等待 ${step.ms || 1000}ms`;
    case "click": {
      let el = null;
      try {
        el = resolveTarget(step.target, step);
      } catch (err) {
        // 自愈：弱模型常在 select 之后追加"点选项"的冗余 click（此时下拉已关、节点不存在）。
        // 目标像区域名（村/镇/…结尾）时改走区域选择控件完成语义等价的选择动作。
        const t = String(step.target || "").trim();
        if (/(村|镇|乡|旗|县|市|省|苏木|嘎查|社区)$/.test(t)) {
          const ctl = findSelectFallback(t, t);
          if (ctl) {
            await elSelectPick(ctl, t);
            return `点击「${step.target}」→ 下拉已关闭，改由区域选择控件完成选中`;
          }
        }
        throw err;
      }
      fireClick(el);
      // 静默失败防线：disabled 按钮上派发 click 事件是无效点击，但执行器会误记成功。
      // 常见原因：表单必填未满足、按钮处于 loading、区域被置灰。
      const disabled =
        el.disabled ||
        el.getAttribute("aria-disabled") === "true" ||
        (el.closest?.(".el-button.is-disabled, .el-button[disabled]") && true);
      if (disabled) {
        throw new Error(`目标「${step.target}」处于禁用状态，点击无效（常见原因：表单必填未满足/按钮加载中/选项被置灰）`);
      }
      return `点击「${step.target}」`;
    }
    case "fill": {
      const el = resolveTarget(step.target, step);
      if (!(el instanceof HTMLInputElement) && !(el instanceof HTMLTextAreaElement)) {
        throw new Error(`目标「${step.target}」不是输入框`);
      }
      el.focus();
      setNativeValue(el, String(step.value ?? ""));
      await sleep(DEFAULT_STEP_DELAY_MS);
      return `填写「${step.target}」= ${step.value}`;
    }
    case "select": {
      const el = resolveTarget(step.target, step);
      await elSelectPick(el, step.value);
      return `选择「${step.target}」= ${step.value}`;
    }
    case "upload": {
      const count = injectFiles(step.target, ctx.files);
      return `注入 ${count} 个附件到「${step.target}」`;
    }
    case "verify": {
      // 先按元素校验；列表行等非可点击元素找不到时，退化为全文校验。
      // 全文只统计页面主体（批次列表等），排除弹窗/下拉/toast——
      // 否则"创建失败弹窗还开着"时，弹窗里的区域/名称文字会伪造校验通过。
      let el = null;
      try {
        el = resolveTarget(step.target, step);
      } catch (err) {
        const expect = String(step.expect_contains || "").trim();
        // 全文只统计页面主体（批次列表等），排除弹窗/下拉/toast/AI 面板——
        // 否则"创建失败弹窗还开着"或"AI 计划文本里提到该名称"会伪造校验通过。
        // 列表刷新是异步的，创建成功后列表可能晚 1~2 秒才出现新行：6 秒窗口内轮询。
        const readPageText = () =>
          [...document.body.children]
            .filter(
              (n) =>
                n.nodeType === 1 &&
                !n.classList.contains("el-overlay") &&
                !n.classList.contains("el-message") &&
                !(n.classList.contains("el-popper") && !n.classList.contains("copilot-drawer")),
            )
            .map((n) => n.innerText || "")
            .join("\n");
        if (expect) {
          for (let i = 0; i < 6; i += 1) {
            if (readPageText().includes(expect)) {
              return `校验通过（页面出现「${expect}」${i > 0 ? `，等待列表刷新 ${i * 800}ms` : ""}）`;
            }
            await sleep(800);
          }
        }
        throw new Error(`校验失败：页面上没有出现「${expect || step.target}」（弹窗可能未关闭或创建未生效）`);
      }
      const expect2 = String(step.expect_contains || "").trim();
      if (expect2 && !el.textContent.includes(expect2)) {
        throw new Error(`校验失败：「${step.target}」区域内未出现「${expect2}」`);
      }
      return expect2 ? `校验通过（含「${expect2}」）` : `目标「${step.target}」存在`;
    }
    case "ask_user": {
      const question = String(step.question || "").trim();
      if (!question) throw new Error("ask_user 步骤缺少 question");
      const answer = await ctx.ask(question);
      return `用户确认：${answer}`;
    }
    default:
      throw new Error(`未知步骤类型：${action}`);
  }
}

/**
 * 执行整个任务单的 steps。
 * @param {Array<{action: string}>} steps 编排层生成的结构化步骤
 * @param {{ask: (q: string) => Promise<string>, onStep?: (desc: string) => void, files?: Map<string, File>}} ctx
 * @returns {Promise<string[]>} 每步的进度描述（供结果回传编排层）
 */
export async function executeGuiSteps(steps, ctx) {
  const log = [];
  const list = Array.isArray(steps) ? steps : [];
  if (!list.length) throw new Error("任务单没有结构化步骤");
  for (const [index, step] of list.entries()) {
    ctx.onStep?.(`步骤 ${index + 1}/${list.length}：${step.action} ${step.target || step.question || ""}`);
    let desc;
    try {
      desc = await runStep(step, ctx);
    } catch (err) {
      // 失败步骤自证：把模型下发的原始 JSON 揉进错误消息，
      // 面板状态行与重规划反馈都能看到它到底生成了什么（弱模型排障关键）。
      const raw = JSON.stringify(step);
      err.message = `第 ${index + 1} 步失败：${err.message}（步骤原文：${raw.slice(0, 200)}）`;
      err.partialLog = log;
      throw err;
    }
    log.push(desc);
    await sleep(DEFAULT_STEP_DELAY_MS);
  }
  return log;
}
