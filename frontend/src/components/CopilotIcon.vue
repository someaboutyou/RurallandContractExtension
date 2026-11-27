<template>
  <!-- AI 助手机器人头像：金属机身 + 青色发光眼睛（参照用户给的机甲猫形象）。
       渐变/滤镜 id 在多实例间重复是刻意的——定义完全一致，浏览器取首个，渲染结果相同。 -->
  <svg :width="size" :height="size" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <defs>
      <linearGradient id="copilot-metal" x1="12" y1="14" x2="36" y2="42" gradientUnits="userSpaceOnUse">
        <stop stop-color="#5c7086" />
        <stop offset="0.5" stop-color="#2c3a4c" />
        <stop offset="1" stop-color="#0e1722" />
      </linearGradient>
      <linearGradient id="copilot-hat" x1="18" y1="3" x2="30" y2="12" gradientUnits="userSpaceOnUse">
        <stop stop-color="#4a5c72" />
        <stop offset="1" stop-color="#1a2634" />
      </linearGradient>
      <filter id="copilot-glow" x="-60%" y="-60%" width="220%" height="220%">
        <feGaussianBlur stdDeviation="1.6" result="blur" />
        <feMerge>
          <feMergeNode in="blur" />
          <feMergeNode in="SourceGraphic" />
        </feMerge>
      </filter>
    </defs>

    <!-- 礼帽 -->
    <rect x="17" y="2" width="14" height="9" rx="2" fill="url(#copilot-hat)" />
    <rect x="13" y="10.5" width="22" height="3" rx="1.5" fill="#63788e" />

    <!-- 侧耳 -->
    <rect x="3" y="22" width="6" height="9" rx="2" fill="#33435a" />
    <rect x="39" y="22" width="6" height="9" rx="2" fill="#33435a" />

    <!-- 头部机身 -->
    <rect x="7" y="13.5" width="34" height="28" rx="9" fill="url(#copilot-metal)" stroke="#7c93ab" stroke-width="1.2" />

    <!-- 面罩 -->
    <rect x="11" y="19.5" width="26" height="14" rx="6" fill="#0a111b" />

    <!-- 眼睛（发光） -->
    <g filter="url(#copilot-glow)">
      <rect x="15.5" y="23" width="6" height="7" rx="3" fill="#35f0ff" />
      <rect x="26.5" y="23" width="6" height="7" rx="3" fill="#35f0ff" />
    </g>

    <!-- 下巴指示灯 -->
    <rect x="20" y="36.5" width="8" height="2" rx="1" fill="#35f0ff" opacity="0.7" />
  </svg>
</template>

<script setup>
defineProps({
  size: {
    type: [Number, String],
    default: 48,
  },
});
</script>
