<template>
  <section class="panel template-page">
    <div class="toolbar template-toolbar">
      <div>
        <div class="panel-title">空白模板下载</div>
        <div class="template-subtitle">
          下载建库所需的空白 Word 模板（由打印模板 HTML 母版渲染生成，版式与 CS 版一致），打印后即可手工填写。
        </div>
      </div>
      <div class="toolbar-actions">
        <el-button :loading="loading" plain @click="loadTemplates">刷新</el-button>
      </div>
    </div>

    <div v-loading="loading" class="template-scroll">
      <el-empty
        v-if="!loading && !templates.length"
        description="暂无可下载的空白模板"
      />

      <section v-for="group in groups" :key="group.name" class="template-group">
        <div class="template-group-title">{{ group.name }}</div>
        <div class="template-grid">
          <article v-for="item in group.items" :key="item.key" class="template-card">
            <div class="template-card-head">
              <span class="template-card-title">{{ item.label }}</span>
              <el-tag type="primary" effect="plain" size="small">{{ item.format }}</el-tag>
            </div>
            <p class="template-card-desc">{{ item.description || "—" }}</p>
            <div class="template-card-meta">
              <span class="template-card-file" :title="item.filename">{{ item.filename }}</span>
            </div>
            <div class="template-card-actions">
              <el-button
                :disabled="!item.available"
                :loading="downloadingKey === item.key"
                type="primary"
                @click="handleDownload(item)"
              >
                {{ item.available ? "下载空白模板" : "模板缺失" }}
              </el-button>
            </div>
          </article>
        </div>
      </section>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import qrcode from "qrcode-generator";

import {
  downloadFarmerPosterWord,
  downloadSurveyTemplate,
  fetchSurveyTemplates,
} from "../api/surveyTemplate";
import { fetchFarmerPortalUrl } from "../api/system";

const loading = ref(false);
const templates = ref([]);
const downloadingKey = ref("");

const groups = computed(() => {
  const buckets = new Map();
  for (const item of templates.value) {
    const name = item.category || "其他";
    if (!buckets.has(name)) buckets.set(name, []);
    buckets.get(name).push(item);
  }
  return Array.from(buckets, ([name, items]) => ({ name, items }));
});

async function loadTemplates() {
  loading.value = true;
  try {
    const { data } = await fetchSurveyTemplates();
    templates.value = data?.data || [];
  } catch {
    ElMessage.error("加载模板清单失败");
  } finally {
    loading.value = false;
  }
}

async function handleDownload(item) {
  if (!item?.available || downloadingKey.value) return;
  downloadingKey.value = item.key;
  try {
    const blob =
      item.key === "farmer-qr-poster"
        ? await downloadPosterWord()
        : (await downloadSurveyTemplate(item.key)).data;
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = item.filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    ElMessage.success(`已下载：${item.label}（${item.key === "farmer-qr-poster" ? "含二维码" : "空白"} Word）`);
  } catch (error) {
    const detail = error?.response?.data?.detail || error?.response?.data;
    if (typeof detail === "string") {
      ElMessage.error(detail);
    } else {
      ElMessage.error("下载模板失败");
    }
  } finally {
    downloadingKey.value = "";
  }
}

// 农户扫码海报：外网门户地址（字典 app_download）→ canvas 画 PNG 二维码 → POST 生成 Word
async function downloadPosterWord() {
  let portalUrl = `${window.location.origin}/p`;
  try {
    const { data } = await fetchFarmerPortalUrl();
    if (data?.data?.url) portalUrl = data.data.url;
  } catch {
    /* 回退本机地址（后端会拦不合规二维码数据，但这个 fallback 总是合法 data-URL） */
  }
  return downloadFarmerPosterWord({
    url: portalUrl,
    qrDataUrl: buildQrPngDataUrl(portalUrl),
  }).then(({ data }) => data);
}

function buildQrPngDataUrl(text) {
  // qrcode-generator 只出 GIF data-URL，而 html_docx 的图片扩展名只认 png/jpeg，
  // 所以用 canvas 按 isDark 逐模块画成 PNG（白色留白 4 模块，便于扫码）。
  const qr = qrcode(0, "M");
  qr.addData(text);
  qr.make();
  const count = qr.getModuleCount();
  const scale = 8;
  const margin = 4;
  const size = (count + margin * 2) * scale;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, size, size);
  ctx.fillStyle = "#000000";
  for (let row = 0; row < count; row += 1) {
    for (let col = 0; col < count; col += 1) {
      if (qr.isDark(row, col)) {
        ctx.fillRect((col + margin) * scale, (row + margin) * scale, scale, scale);
      }
    }
  }
  return canvas.toDataURL("image/png");
}

onMounted(loadTemplates);
</script>

<style scoped>
.template-page {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.template-toolbar {
  align-items: flex-start;
}

.template-subtitle {
  margin-top: -4px;
  color: var(--muted);
  font-size: 13px;
  line-height: 1.6;
}

.template-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  padding-right: 4px;
}

.template-group + .template-group {
  margin-top: 18px;
}

.template-group-title {
  margin-bottom: 10px;
  padding-left: 8px;
  border-left: 3px solid var(--accent);
  color: var(--text);
  font-size: 15px;
  font-weight: 700;
}

.template-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 12px;
}

.template-card {
  display: flex;
  flex-direction: column;
  min-height: 168px;
  padding: 14px 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  background: var(--panel-strong);
  box-shadow: var(--shadow);
}

.template-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.template-card-title {
  color: var(--text);
  font-size: 15px;
  font-weight: 700;
}

.template-card-desc {
  flex: 1 1 auto;
  margin: 10px 0;
  color: var(--muted);
  font-size: 13px;
  line-height: 1.6;
}

.template-card-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  color: var(--muted);
  font-size: 12px;
}

.template-card-file {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.template-card-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}

@media (max-width: 640px) {
  .template-grid {
    grid-template-columns: 1fr;
  }
}
</style>
