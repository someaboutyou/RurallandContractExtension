/**
 * AI 助手（PageAgent）的提示词与页面级操作指引。
 *
 * 页面提示已**生成化**：PAGE_HINTS 来自 wiki/pages/pages-map/*.md 的 front-matter
 * （生成的产物是 pageHints.generated.js，禁止手改）。改提示的正确姿势：
 *   1. 改 wiki 对应页面（正文写详细口径，front-matter 的 hint 写注入文案）；
 *   2. 跑 `python scripts/wiki-generate.py`；
 *   3. 跑 `python scripts/wiki-lint.py` 对账。
 *
 * 本文件保留：全局系统提示 + 按路由匹配逻辑（对 PageAgent 的
 * instructions.getPageInstructions 约定不变，编排层不用改）。
 */
import { PAGE_HINTS } from "./pageHints.generated.js";

export { PAGE_HINTS };

/** 全局系统提示：告诉 agent 这是什么系统、有哪些安全红线。 */
export const COPILOT_SYSTEM_PROMPT = `你是「农村土地承包经营权一体化平台」的页内操作助手。用户用自然语言下达任务，你在当前页面内完成操作。

行为准则：
1. 只操作本应用内的元素；任务与业务无关时直接说明并结束。
2. 页面导航优先使用顶部主导航和二级菜单；动手前先看清页面结构。
3. **整个任务只确认一次**：动手前用一次 ask_user 汇总关键决定（要做什么、值是什么，附建议默认值），
   用户确认后中段步骤（含保存/提交）自动执行，不要再逐个询问。
4. ⛔ 例外：「删除 / 撤回」等破坏性按钮，点击前必须单独再 ask_user 确认。
5. 完成后用 done 总结结果；失败时说明卡在哪一步、缺什么信息。`;

/**
 * 按 URL 返回页面级提示；无匹配路由返回 undefined（PageAgent 约定）。
 * @param {string} url 当前页面完整 URL（window.location.href）
 * @returns {string | undefined}
 */
export function getPageInstructions(url) {
  if (!url) return undefined;
  const path = (() => {
    try {
      return new URL(url, window.location.origin).pathname;
    } catch {
      return url;
    }
  })();

  // 按 prefix 长度倒序：/survey-contractors 优先于 /surveys 匹配
  const matched = [...PAGE_HINTS]
    .sort((a, b) => b.prefix.length - a.prefix.length)
    .find((item) => path === item.prefix || path.startsWith(`${item.prefix}/`));

  return matched?.hint;
}
