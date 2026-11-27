/**
 * 服务器影像库 composable：列表 / 上传 / 删除 / 刷新。
 * 供 ParcelInfoPanel（调查录入）与 GisView 共用。
 */
import { computed, ref } from "vue";
import { ElMessage } from "element-plus";
import { useAuthStore } from "../stores/auth";
import {
  deleteTifImagery,
  fetchTifImageryList,
  refreshTifImagery,
  uploadTifImagery,
} from "../api/tifImagery";

export function useServerTifLibrary() {
  const authStore = useAuthStore();
  const items = ref([]);
  const loading = ref(false);
  const uploading = ref(false);
  const uploadProgress = ref(0);
  // 管理口径与后端一致：layers.manage 才能上传/删除
  const canManage = computed(() => authStore.hasPermission("layers.manage"));

  async function load({ quiet = false } = {}) {
    if (!quiet) loading.value = true;
    try {
      const { data } = await fetchTifImageryList();
      items.value = data.data || [];
      return items.value;
    } catch (error) {
      console.error("服务器影像列表加载失败:", error);
      if (!quiet) ElMessage.error("服务器影像列表加载失败");
      return [];
    } finally {
      loading.value = false;
    }
  }

  /** 上传本地文件到服务器影像库（大文件耗时长，带进度）。 */
  async function upload(file) {
    if (!file) return null;
    if (file.size > 5 * 1024 * 1024 * 1024) {
      ElMessage.error("文件超过 5GB 上限，请改用「控制中心 → TIF 金字塔转换」发布到服务器");
      return null;
    }
    uploading.value = true;
    uploadProgress.value = 0;
    try {
      const { data } = await uploadTifImagery(file, (event) => {
        if (event.total) uploadProgress.value = Math.round((event.loaded / event.total) * 100);
      });
      ElMessage.success(`已上传 ${data.data.name}`);
      await load({ quiet: true });
      return data.data;
    } catch (error) {
      console.error("影像上传失败:", error);
      ElMessage.error(error?.response?.data?.detail || "影像上传失败");
      return null;
    } finally {
      uploading.value = false;
      uploadProgress.value = 0;
    }
  }

  async function remove(item) {
    try {
      await deleteTifImagery(item.id);
      ElMessage.success(`已删除 ${item.name}`);
      await load({ quiet: true });
      return true;
    } catch (error) {
      console.error("影像删除失败:", error);
      ElMessage.error(error?.response?.data?.detail || "影像删除失败");
      return false;
    }
  }

  async function refresh() {
    loading.value = true;
    try {
      await refreshTifImagery();
    } catch (error) {
      // 扫描失败不拦列表
      console.warn("影像目录重扫失败:", error);
    } finally {
      await load({ quiet: true });
    }
  }

  return {
    items,
    loading,
    uploading,
    uploadProgress,
    canManage,
    load,
    upload,
    remove,
    refresh,
  };
}
