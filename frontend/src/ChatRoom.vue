<script setup>
import { computed, nextTick, onMounted, onUnmounted, reactive, ref } from 'vue';
import { post, request } from './api';

const props = defineProps({ user: { type: Object, required: true } });
const emit = defineEmits(['expired', 'signed-out']);
const rooms = ref([]);
const activeId = ref('');
const roomStates = reactive({});
const room = computed(() => rooms.value.find((item) => item.id === activeId.value));
const state = computed(() => roomStates[activeId.value]);
const connectionStatus = ref('connecting');
const statusLabel = {
  connecting: '连接中',
  connected: '已连接',
  reconnecting: '正在重连'
};
const list = ref(null);
const nearBottom = ref(true);
const newMessages = ref(false);
const loadingOlder = ref(false);
const leaving = ref(false);
const error = ref('');
const confirmationTimers = new Map();
const timeFormat = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit' });

let socket = null;
let reconnectTimer = null;
let disposed = false;
let historyRequest = 0;

function historyUrl(roomId, params) {
  return '/rooms/' + encodeURIComponent(roomId) + '/messages?' + new URLSearchParams(params);
}

function stopSocket() {
  clearTimeout(reconnectTimer);
  const connection = socket;
  socket = null;
  connection?.close();
}

function scrollToBottom() {
  newMessages.value = false;
  nextTick(() => {
    if (list.value) list.value.scrollTop = list.value.scrollHeight;
    nearBottom.value = true;
  });
}

function onScroll() {
  const element = list.value;
  nearBottom.value = element.scrollHeight - element.scrollTop - element.clientHeight < 40;
  if (nearBottom.value) newMessages.value = false;
}

function clearConfirmation(id) {
  clearTimeout(confirmationTimers.get(id));
  confirmationTimers.delete(id);
}

function markUnconfirmed(roomState) {
  roomState?.pending.forEach((message) => {
    clearConfirmation(message.clientId);
    if (message.sending) {
      message.sending = false;
      message.error = '未收到发送确认';
    }
  });
}

function mergeMessages(roomState, messages) {
  const known = new Map(roomState.messages.map((message) => [message.id, message]));
  for (const message of messages) {
    known.set(message.id, message);
    if (message.sender_id === props.user.id) {
      clearConfirmation(message.client_message_id);
      roomState.pending = roomState.pending.filter((item) => item.clientId !== message.client_message_id);
    }
  }
  roomState.messages = [...known.values()].sort((first, second) => first.id - second.id);
}

async function synchronize(roomId, roomState, through, connection) {
  if (!roomState.initialized) {
    const page = await request(historyUrl(roomId, { through }));
    if (socket !== connection) return;
    mergeMessages(roomState, page.messages);
    roomState.hasOlder = page.has_more;
    roomState.initialized = true;
    return;
  }

  let after = roomState.messages.at(-1)?.id ?? 0;
  while (after < through) {
    const page = await request(historyUrl(roomId, { after, through, limit: 100 }));
    if (socket !== connection) return;
    mergeMessages(roomState, page.messages);
    if (!page.has_more) break;
    after = page.messages.at(-1).id;
  }
}

function connect(roomId) {
  const roomState = roomStates[roomId];
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const url = protocol + '//' + window.location.host + '/ws/rooms/' + encodeURIComponent(roomId);
  const connection = new WebSocket(url);
  socket = connection;
  const buffered = [];
  let syncing = true;

  connection.addEventListener('message', async (event) => {
    if (socket !== connection) return;
    const packet = JSON.parse(event.data);
    if (packet.type === 'ready') {
      try {
        await synchronize(roomId, roomState, packet.through, connection);
        if (socket !== connection) return;
        mergeMessages(roomState, buffered);
        syncing = false;
        connectionStatus.value = 'connected';
        error.value = '';
        scrollToBottom();
      } catch (failure) {
        if (socket !== connection) return;
        if (failure.status === 401) {
          emit('expired');
        } else {
          error.value = '暂时无法同步聊天记录，正在重试。';
          connection.close();
        }
      }
    } else if (packet.type === 'message' || packet.type === 'ack') {
      if (syncing) {
        buffered.push(packet.message);
        return;
      }
      const isNew = !roomState.messages.some((message) => message.id === packet.message.id);
      mergeMessages(roomState, [packet.message]);
      if (isNew) {
        if (nearBottom.value || packet.message.sender_id === props.user.id) scrollToBottom();
        else newMessages.value = true;
      }
    } else if (packet.type === 'error') {
      const pending = roomState.pending.find((item) => item.clientId === packet.client_message_id);
      if (pending) {
        clearConfirmation(pending.clientId);
        pending.sending = false;
        pending.error = packet.detail;
      } else {
        error.value = packet.detail;
      }
    }
  });

  connection.addEventListener('close', async (event) => {
    if (socket !== connection || disposed || leaving.value) return;
    markUnconfirmed(roomState);
    connectionStatus.value = 'reconnecting';
    if (event.code === 4401) {
      emit('expired');
      return;
    }
    try {
      await request('/session');
    } catch (failure) {
      if (socket !== connection || disposed || leaving.value) return;
      if (failure.status === 401) {
        emit('expired');
        return;
      }
    }
    if (socket === connection && !disposed) {
      reconnectTimer = setTimeout(() => connect(roomId), 1200);
    }
  });
}

function selectRoom(nextId) {
  if (activeId.value === nextId) return;
  markUnconfirmed(state.value);
  stopSocket();
  historyRequest += 1;
  activeId.value = nextId;
  roomStates[nextId] ??= { messages: [], pending: [], draft: '', initialized: false, hasOlder: false };
  newMessages.value = false;
  loadingOlder.value = false;
  error.value = '';
  connectionStatus.value = 'connecting';
  connect(nextId);
}

async function loadOlder() {
  const roomId = activeId.value;
  const roomState = state.value;
  const earliest = roomState.messages[0]?.id;
  if (loadingOlder.value || !earliest) return;
  const requestId = ++historyRequest;
  loadingOlder.value = true;
  error.value = '';
  try {
    const page = await request(historyUrl(roomId, { before: earliest }));
    if (requestId !== historyRequest || disposed) return;
    const top = list.value.scrollTop;
    const beforeHeight = list.value.scrollHeight;
    mergeMessages(roomState, page.messages);
    roomState.hasOlder = page.has_more;
    await nextTick();
    if (requestId === historyRequest && !disposed) list.value.scrollTop = top + list.value.scrollHeight - beforeHeight;
  } catch (failure) {
    if (requestId === historyRequest && !disposed) {
      if (failure.status === 401) emit('expired');
      else error.value = failure.message;
    }
  } finally {
    if (requestId === historyRequest && !disposed) loadingOlder.value = false;
  }
}

function sendPending(message) {
  if (connectionStatus.value !== 'connected' || socket?.readyState !== WebSocket.OPEN) return;
  message.sending = true;
  message.error = '';
  socket.send(JSON.stringify({ type: 'send', client_message_id: message.clientId, body: message.body }));
  confirmationTimers.set(message.clientId, setTimeout(() => {
    confirmationTimers.delete(message.clientId);
    message.sending = false;
    message.error = '未收到发送确认';
  }, 5000));
}

function sendDraft() {
  if (connectionStatus.value !== 'connected' || socket?.readyState !== WebSocket.OPEN) return;
  const body = state.value.draft.trim();
  if (!body) return;
  if ([...body].length > 500) {
    error.value = '消息最多 500 个字符。';
    return;
  }
  const message = reactive({ clientId: crypto.randomUUID(), body, sending: false, error: '' });
  state.value.pending.push(message);
  state.value.draft = '';
  error.value = '';
  sendPending(message);
  scrollToBottom();
}

function submitOnEnter(event) {
  if (event.isComposing || event.shiftKey) return;
  event.preventDefault();
  sendDraft();
}

async function logout() {
  leaving.value = true;
  try {
    await post('/logout');
    emit('signed-out');
  } catch (failure) {
    error.value = failure.message;
    if (activeId.value && socket?.readyState === WebSocket.CLOSED) connect(activeId.value);
  } finally {
    leaving.value = false;
  }
}

async function loadRooms() {
  try {
    rooms.value = await request('/rooms');
    if (rooms.value.length) selectRoom(rooms.value[0].id);
  } catch (failure) {
    if (failure.status === 401) emit('expired');
    else error.value = failure.message;
  }
}

onMounted(loadRooms);
onUnmounted(() => {
  disposed = true;
  stopSocket();
  confirmationTimers.forEach(clearTimeout);
});
</script>

<template>
  <main class="chat-page">
    <div class="chat-shell">
      <aside class="room-sidebar" aria-label="聊天室导航">
        <h1>在线聊天室</h1>
        <nav class="room-list" aria-label="房间">
          <button
            v-for="item in rooms"
            :key="item.id"
            class="room-button"
            type="button"
            :aria-pressed="item.id === activeId"
            @click="selectRoom(item.id)"
          >
            <span class="room-mark" aria-hidden="true">#</span>
            {{ item.name }}
          </button>
        </nav>
        <div class="account">
          <span class="account-name">{{ user.username }}</span>
          <button class="text-button" type="button" :disabled="leaving" @click="logout">退出</button>
        </div>
      </aside>

      <section v-if="room && state" class="chat-content" aria-labelledby="room-title">
        <header class="chat-header">
          <h2 id="room-title">{{ room.name }}</h2>
          <span class="connection" :data-state="connectionStatus" role="status">{{ statusLabel[connectionStatus] }}</span>
        </header>
        <div ref="list" class="history" tabindex="0" aria-label="聊天记录" @scroll="onScroll">
          <button v-if="state.hasOlder" class="outline older" type="button" :disabled="loadingOlder" @click="loadOlder">
            {{ loadingOlder ? '加载中…' : '加载更早的消息' }}
          </button>
          <p v-if="state.initialized && !state.messages.length && !state.pending.length" class="empty">
            还没有消息
          </p>
          <div class="messages" role="log" aria-label="房间消息">
            <article
              v-for="message in state.messages"
              :key="message.id"
              class="message"
              :class="{ mine: message.sender_id === user.id }"
            >
              <p class="message-meta">
                {{ message.sender_id === user.id ? '我' : message.sender }}
                <time :datetime="message.created_at">{{ timeFormat.format(new Date(message.created_at)) }}</time>
              </p>
              <p class="bubble">{{ message.body }}</p>
            </article>
            <article v-for="message in state.pending" :key="message.clientId" class="message mine">
              <p class="bubble">{{ message.body }}</p>
              <p v-if="message.sending" class="message-meta">发送中…</p>
              <div v-else class="pending-error">
                {{ message.error }}
                <button
                  class="text-button"
                  type="button"
                  :disabled="connectionStatus !== 'connected'"
                  @click="sendPending(message)"
                >重试</button>
              </div>
            </article>
          </div>
        </div>
        <div class="composer-area">
          <button v-if="newMessages" class="outline new-messages" type="button" @click="scrollToBottom">查看新消息</button>
          <p v-if="error" class="error composer-error" role="alert">{{ error }}</p>
          <form class="composer" @submit.prevent="sendDraft">
            <textarea v-model="state.draft" rows="1" aria-label="消息" placeholder="输入消息" @keydown.enter="submitOnEnter"></textarea>
            <button class="primary" type="submit" :disabled="connectionStatus !== 'connected' || !state.draft.trim()">
              发送
            </button>
          </form>
        </div>
      </section>
      <section v-else class="empty loading-rooms">
        <template v-if="error">
          <p class="error" role="alert">{{ error }}</p>
          <button class="outline" type="button" @click="loadRooms">重新加载</button>
        </template>
        <p v-else role="status">正在加载房间…</p>
      </section>
    </div>
  </main>
</template>
