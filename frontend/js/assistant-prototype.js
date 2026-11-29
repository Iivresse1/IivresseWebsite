// Local interaction prototype. Conversation and settings state live in this tab.
const form = document.querySelector('[data-chat-form]');
const input = form.querySelector('textarea');
const send = form.querySelector('[type="submit"]');
const empty = document.querySelector('[data-chat-empty]');
const messages = document.querySelector('[data-chat-messages]');
const threads = document.querySelector('[data-chat-threads]');
const search = document.querySelector('[data-chat-search]');
const archive = document.querySelector('[data-chat-archive]');
const status = document.querySelector('[data-chat-status]');
const image = form.querySelector('[data-chat-image]');
const attachment = form.querySelector('[data-chat-attachment]');
const imagePreview = form.querySelector('[data-chat-image-preview]');
const markdown = window.markdownit();
const conversations = [];
let active = null;
let isReplying = false;
let attachmentUrl = '';

const replyBlocks = [
  '这里是 **livresse** 的个人网站，收录了项目与实验。',
  '你可以从首页浏览项目，在「计划」里整理待办，或在这里继续了解站点内容。',
  '> 如果你想从某个项目开始，可以告诉我它的名字。'
];

function renderThreads() {
  const archived = archive.getAttribute('aria-pressed') === 'true';
  const query = search.value.trim().toLowerCase();
  const items = archived ? [] : conversations.filter(({ title }) => title.toLowerCase().includes(query));
  threads.replaceChildren();
  for (const conversation of items) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'assistant-thread-link';
    button.setAttribute('aria-current', String(conversation === active));
    const label = document.createElement('span');
    label.textContent = conversation.title;
    button.append(label);
    button.addEventListener('click', () => showConversation(conversation));
    threads.append(button);
  }
  const noResults = document.querySelector('[data-chat-search-empty]');
  noResults.hidden = items.length > 0 || (!archived && !query);
  noResults.textContent = archived ? '没有已归档的会话' : '没有匹配的会话';
}

function updateComposer() {
  send.disabled = isReplying || (!input.value.trim() && !attachmentUrl);
  status.textContent = isReplying ? '助手正在回复…' : '';
}

function clearAttachment() {
  if (attachmentUrl) URL.revokeObjectURL(attachmentUrl);
  attachmentUrl = '';
  image.value = '';
  imagePreview.removeAttribute('src');
  attachment.hidden = true;
}

function showConversation(conversation) {
  active = conversation;
  messages.replaceChildren(...(conversation?.messages ?? []));
  messages.hidden = !conversation;
  empty.hidden = Boolean(conversation);
  messages.scrollTop = messages.scrollHeight;
  input.value = '';
  clearAttachment();
  renderThreads();
  updateComposer();
}

function addMessage(conversation, role, text = '', picture = '') {
  const message = document.createElement('div');
  message.className = `helper-message helper-message-${role}`;
  const label = document.createElement('span');
  label.className = 'visually-hidden';
  label.textContent = role === 'user' ? '你' : '助手';
  const body = document.createElement('div');
  body.className = 'chat-message-body';
  body.textContent = text;
  message.append(label);
  if (picture) {
    const thumbnail = document.createElement('img');
    thumbnail.className = 'chat-message-image';
    thumbnail.alt = '消息附图';
    thumbnail.src = picture;
    message.append(thumbnail);
  }
  if (role === 'user') message.classList.add('is-sent');
  else body.classList.add('chat-markdown');
  message.append(body);
  conversation.messages.push(message);
  messages.append(message);
  return body;
}

function releaseUserBubble(userMessage) {
  // The scale-down settles on the next frame, which also gives the
  // transition time to run in browsers without @starting-style.
  requestAnimationFrame(() => userMessage.classList.remove('is-sent'));
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const text = input.value.trim();
  if (isReplying || (!text && !attachmentUrl)) return;

  const conversation = active ?? { title: text || '图片会话', messages: [] };
  if (!active) conversations.unshift(conversation);
  active = conversation;
  archive.setAttribute('aria-pressed', 'false');
  search.value = '';
  const picture = attachmentUrl ? URL.createObjectURL(image.files[0]) : '';
  messages.hidden = false;
  empty.hidden = true;
  const userMessage = addMessage(conversation, 'user', text, picture).parentElement;
  releaseUserBubble(userMessage);
  const reply = addMessage(conversation, 'assistant');
  reply.parentElement.hidden = true;
  input.value = '';
  clearAttachment();
  isReplying = true;
  renderThreads();
  updateComposer();
  input.focus();
  messages.scrollTop = messages.scrollHeight;

  for (const block of replyBlocks) {
    await new Promise((resolve) => setTimeout(resolve, 340));
    const followReply = messages.scrollHeight - messages.clientHeight - messages.scrollTop < 32;
    const template = document.createElement('template');
    template.innerHTML = markdown.render(block);
    const section = template.content.firstElementChild;
    section.classList.add('prototype-reply-block', 'is-hidden');
    reply.parentElement.hidden = false;
    reply.append(section);
    requestAnimationFrame(() => section.classList.remove('is-hidden'));
    if (active === conversation && followReply) messages.scrollTop = messages.scrollHeight;
  }
  isReplying = false;
  updateComposer();
});

input.addEventListener('input', updateComposer);
input.addEventListener('keydown', (event) => {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  form.requestSubmit(send);
});
document.querySelector('.prototype-prompt').addEventListener('click', () => {
  input.value = '介绍一下这个网站';
  updateComposer();
  form.requestSubmit(send);
});
document.querySelector('[data-chat-new]').addEventListener('click', () => {
  archive.setAttribute('aria-pressed', 'false');
  search.value = '';
  showConversation(null);
  input.focus();
});
search.addEventListener('input', renderThreads);
archive.addEventListener('click', () => {
  archive.setAttribute('aria-pressed', String(archive.getAttribute('aria-pressed') !== 'true'));
  renderThreads();
});

form.querySelector('[data-chat-image-add]').addEventListener('click', () => image.click());
form.querySelector('[data-chat-image-remove]').addEventListener('click', () => {
  clearAttachment();
  updateComposer();
  input.focus();
});
image.addEventListener('change', () => {
  const file = image.files[0];
  if (!file) return;
  if (attachmentUrl) URL.revokeObjectURL(attachmentUrl);
  attachmentUrl = URL.createObjectURL(file);
  imagePreview.src = attachmentUrl;
  form.querySelector('[data-chat-image-name]').textContent = file.name;
  attachment.hidden = false;
  updateComposer();
});
document.querySelector('[data-prototype-home]').addEventListener('click', () => {
  location.href = 'index.html#home';
});

const dialog = document.querySelector('#assistant-settings');
const settingsForm = dialog.querySelector('form');
const fields = settingsForm.elements;
const customFields = dialog.querySelector('[data-settings-model-fields]');
const defaultModel = dialog.querySelector('[data-settings-model-default]');
const settingsStatus = dialog.querySelector('[data-settings-status]');
const clearSearchKeyToggle = dialog.querySelector('[data-settings-clear-search]');
const emptySettings = { useCustomModel: false, modelName: '', baseUrl: '', hasModelKey: false, hasSearchKey: false };
let settings = { ...emptySettings };

function updateModelFields() {
  const enabled = fields.custom_model.checked;
  customFields.hidden = !enabled;
  defaultModel.hidden = enabled;
  for (const name of ['model', 'base_url', 'api_key']) fields[name].disabled = !enabled;
  fields.model.required = enabled;
}

function showSettings() {
  settingsForm.reset();
  fields.custom_model.checked = settings.useCustomModel;
  fields.model.value = settings.modelName;
  fields.base_url.value = settings.baseUrl;
  fields.api_key.placeholder = settings.hasModelKey ? '已保存，留空保留' : '';
  fields.tavily_key.placeholder = settings.hasSearchKey ? '已保存，留空保留' : '';
  fields.tavily_key.disabled = false;
  clearSearchKeyToggle.hidden = !settings.hasSearchKey;
  updateModelFields();
}

document.querySelector('[data-assistant-settings]').addEventListener('click', () => {
  settingsStatus.textContent = '';
  showSettings();
  dialog.showModal();
});
dialog.querySelector('[data-settings-close]').addEventListener('click', () => dialog.close());
dialog.addEventListener('close', () => settingsForm.reset());
fields.custom_model.addEventListener('change', updateModelFields);
fields.clear_tavily.addEventListener('change', () => {
  fields.tavily_key.disabled = fields.clear_tavily.checked;
});
settingsForm.addEventListener('submit', (event) => {
  event.preventDefault();
  const useCustomModel = fields.custom_model.checked;
  settings = {
    useCustomModel,
    modelName: useCustomModel ? fields.model.value.trim() : '',
    baseUrl: useCustomModel ? fields.base_url.value.trim() : '',
    hasModelKey: useCustomModel && (Boolean(fields.api_key.value) || settings.hasModelKey),
    hasSearchKey: !fields.clear_tavily.checked && (Boolean(fields.tavily_key.value) || settings.hasSearchKey)
  };
  showSettings();
  settingsStatus.dataset.tone = 'success';
  settingsStatus.textContent = '已保存到本次预览。';
});
