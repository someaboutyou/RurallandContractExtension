<template>
  <div class="login-shell">
    <div class="login-light-lines" aria-hidden="true">
      <span class="login-light-line login-light-line--one"></span>
      <span class="login-light-line login-light-line--two"></span>
      <span class="login-light-line login-light-line--three"></span>
      <span class="login-light-line login-light-line--four"></span>
    </div>
    <footer class="login-footer">
      <img src="../../assets/images/brand-icon.png" alt="坤元智图" />
      <span>坤元智图</span>
    </footer>
    <section class="login-hero">
      <div class="brand-row">
        <img class="brand-logo" src="../../assets/images/brand-icon.png" alt="智图延包管理系统" />
        <div class="brand-text">
          <div class="brand-name">
            <span class="ai-plus">AI<i>+</i></span>智图延包管理系统
          </div>
        </div>
      </div>
      <div class="brand-desc">
        <div class="brand-desc-main">AI+ 智能延包 · 六级区域权限 · 移动端外业</div>
        <div class="brand-desc-tags">
          <span>免安装 · 打开即用</span>
          <span>NY/T 2539 标准建库</span>
        </div>
      </div>
    </section>

    <div class="login-right">
      <section class="login-card">
      <div class="panel-title">登录系统</div>
      <div class="login-tip">默认演示账号：admin / Admin123456</div>

      <el-form
        ref="formRef"
        :model="form"
        :rules="rules"
        class="compact-form"
        label-position="top"
        status-icon
        @submit.prevent="handleSubmit"
      >
        <el-form-item label="用户名" prop="username">
          <el-input v-model="form.username" placeholder="请输入用户名" />
        </el-form-item>

        <el-form-item label="密码" prop="password">
          <el-input
            v-model="form.password"
            placeholder="请输入密码"
            show-password
            type="password"
            @keyup.enter="handleSubmit"
          />
        </el-form-item>

        <el-alert
          v-if="errorMessage"
          :closable="false"
          :title="errorMessage"
          class="login-alert"
          type="error"
        />

        <transition name="wechat-hint-fade">
          <div v-if="showWechatHint" class="wechat-hint">
            <span class="wechat-hint-text">密码有误？请扫描右侧微信二维码，添加微信获取最新登录密码。</span>
          </div>
        </transition>

        <el-button
          :loading="authStore.loading"
          class="login-button"
          type="success"
          @click="handleSubmit"
        >
          登录
        </el-button>
      </el-form>
    </section>

      <aside
        class="wechat-side"
        :class="{ 'is-shaking': wechatShaking }"
        @animationend="wechatShaking = false"
      >
        <img class="wechat-qrcode" src="../../assets/images/wechat-qrcode.jpg" alt="微信服务二维码" />
      </aside>
    </div>
  </div>
</template>

<script setup>
import { reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";

import { useAuthStore } from "../stores/auth";

const router = useRouter();
const route = useRoute();
const authStore = useAuthStore();
const errorMessage = ref("");
const formRef = ref();
const showWechatHint = ref(false);
const wechatShaking = ref(false);

const form = reactive({
  username: "admin",
  password: "Admin123456",
});

const rules = {
  username: [{ required: true, message: "请输入用户名", trigger: "blur" }],
  password: [{ required: true, message: "请输入密码", trigger: "blur" }],
};

function triggerWechatShake() {
  wechatShaking.value = false;
  requestAnimationFrame(() => {
    wechatShaking.value = true;
  });
}

async function handleSubmit() {
  errorMessage.value = "";
  showWechatHint.value = false;
  const valid = await formRef.value.validate().catch(() => false);
  if (!valid) {
    return;
  }

  try {
    await authStore.login(form);
    const redirect = typeof route.query.redirect === "string" ? route.query.redirect : "/surveys";
    router.push(redirect);
  } catch (error) {
    errorMessage.value = error.response?.data?.detail || "登录失败，请检查用户名和密码";
    // 密码/凭证类失败（401/400/403）或服务不可达时，引导扫码加微信取密码
    const status = error.response?.status;
    if (!status || [400, 401, 403].includes(status)) {
      showWechatHint.value = true;
      triggerWechatShake();
    }
  }
}
</script>
