<script setup>
import { onMounted, ref } from 'vue';
import { post, request } from './api';
import ChatRoom from './ChatRoom.vue';

const user = ref(null);
const checking = ref(true);
const mode = ref('login');
const username = ref('');
const password = ref('');
const busy = ref(false);
const error = ref('');
const notice = ref('');

function selectMode(value) {
  mode.value = value;
  password.value = '';
  error.value = '';
  notice.value = '';
}

function returnToLogin(message = '') {
  selectMode('login');
  user.value = null;
  notice.value = message;
}

async function authenticate() {
  if (busy.value) return;
  error.value = '';
  notice.value = '';
  busy.value = true;
  try {
    const credentials = { username: username.value.trim(), password: password.value };
    if (mode.value === 'register') {
      await post('/register', credentials);
      selectMode('login');
      notice.value = '注册成功，请登录。';
    } else {
      user.value = await post('/login', credentials);
      password.value = '';
    }
  } catch (failure) {
    error.value = failure.message;
  } finally {
    busy.value = false;
  }
}

onMounted(async () => {
  try {
    user.value = await request('/session');
  } catch (failure) {
    if (failure.status !== 401) error.value = '无法连接到服务，请检查后端是否已启动。';
  } finally {
    checking.value = false;
  }
});
</script>

<template>
  <ChatRoom
    v-if="user"
    :user="user"
    @signed-out="returnToLogin()"
    @expired="returnToLogin('登录已过期，请重新登录。')"
  />
  <main v-else class="auth-page">
    <section class="auth-card" aria-labelledby="auth-title">
      <h1 id="auth-title">在线聊天室</h1>
      <p v-if="checking" class="muted" role="status">正在检查登录状态…</p>
      <template v-else>
        <div class="auth-modes" aria-label="账户操作">
          <button type="button" :aria-pressed="mode === 'login'" :disabled="busy" @click="selectMode('login')">
            登录
          </button>
          <button type="button" :aria-pressed="mode === 'register'" :disabled="busy" @click="selectMode('register')">
            注册
          </button>
        </div>
        <form class="auth-form" @submit.prevent="authenticate">
          <label for="username">用户名</label>
          <input id="username" v-model="username" autocomplete="username" required :disabled="busy">
          <label for="password">密码</label>
          <input
            id="password"
            v-model="password"
            type="password"
            :autocomplete="mode === 'login' ? 'current-password' : 'new-password'"
            :aria-describedby="mode === 'register' ? 'auth-hint' : undefined"
            required
            :disabled="busy"
          >
          <p v-if="mode === 'register'" id="auth-hint" class="muted">
            用户名 2–24 个字符，密码至少 8 个字符。
          </p>
          <p v-if="notice" class="form-notice" role="status">{{ notice }}</p>
          <p v-if="error" class="error" role="alert">{{ error }}</p>
          <button class="primary auth-submit" type="submit" :disabled="busy">
            {{ busy ? '处理中…' : mode === 'login' ? '登录' : '注册账号' }}
          </button>
        </form>
      </template>
    </section>
  </main>
</template>
