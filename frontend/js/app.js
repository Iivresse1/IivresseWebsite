const panels = [...document.querySelectorAll('.panel')];
const links = [...document.querySelectorAll('[data-view]')];
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

const helperWidget = document.querySelector('[data-helper-widget]');
const helperOrb = document.querySelector('[data-helper-toggle]');
const cloudShape = document.querySelector('.cloud-shape');
const helperMessages = document.querySelector('[data-helper-messages]');
const helperForm = document.querySelector('[data-helper-form]');
const helperInput = document.querySelector('[data-helper-input]');
const helperSubmit = helperForm.querySelector('button[type="submit"]');
const chatForm = document.querySelector('[data-chat-form]');
const chatInput = chatForm.querySelector('textarea');
const chatSubmit = chatForm.querySelector('button[type="submit"]');
const chatImage = chatForm.querySelector('[data-chat-image]');
const chatImageAdd = chatForm.querySelector('[data-chat-image-add]');
const chatAttachment = chatForm.querySelector('[data-chat-attachment]');
const chatImagePreview = chatForm.querySelector('[data-chat-image-preview]');
const chatImageName = chatForm.querySelector('[data-chat-image-name]');
const chatImageRemove = chatForm.querySelector('[data-chat-image-remove]');
const chatModel = chatForm.querySelector('[data-chat-model]');
const chatVoice = chatForm.querySelector('[data-chat-voice]');
const chatMessages = document.querySelector('[data-chat-messages]');
const chatEmpty = document.querySelector('[data-chat-empty]');
const chatStatus = document.querySelector('[data-chat-status]');
const chatThreads = document.querySelector('[data-chat-threads]');
const chatSearch = document.querySelector('[data-chat-search]');
const chatSearchEmpty = document.querySelector('[data-chat-search-empty]');
const chatNew = document.querySelector('[data-chat-new]');
const chatArchive = document.querySelector('[data-chat-archive]');
const helperHiddenViews = new Set(['assistant', 'leisure']);
let helperPosition = null;
let helperDrag = null;
let helperComposerAnimations = [];
let suppressHelperClick = false;
let account = null;
const chatsByThreadId = new Map();
const pendingChats = new Set();
const threadActionErrors = new Map();
let chatThreadRevision = 0;
let chatView = 0;
let activeChat = createChatSession();
let threadIds = [];
let threadTitles = {};
let threadModels = {};
let chatModelRevision = 0;
let archivedThreads = new Set();
const deletingThreads = new Set();
let chatImageData = '';
const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
const chatRecognition = SpeechRecognition ? new SpeechRecognition() : null;

function helperViewport() {
  const viewport = window.visualViewport;
  const left = viewport?.offsetLeft ?? 0;
  const top = viewport?.offsetTop ?? 0;
  return {
    left: left + 8,
    top: top + 8,
    right: left + (viewport?.width ?? document.documentElement.clientWidth) - 8,
    bottom: top + (viewport?.height ?? document.documentElement.clientHeight) - 8
  };
}

function clampHelperPosition(left, top) {
  const bounds = helperViewport();
  const width = helperOrb.offsetWidth;
  const height = helperOrb.offsetHeight;
  return {
    left: Math.max(bounds.left, Math.min(bounds.right - width, left)),
    top: Math.max(bounds.top, Math.min(bounds.bottom - height, top))
  };
}

function applyHelperPosition(left, top, remember = true) {
  const position = clampHelperPosition(left, top);
  if (remember) helperPosition = position;
  helperOrb.style.left = `${position.left}px`;
  helperOrb.style.top = `${position.top}px`;
  placeHelperChat();
}

function placeHelperOrb() {
  if (!helperPosition) {
    const margin = window.innerWidth <= 768 ? 18 : 28;
    applyHelperPosition(
      window.innerWidth - helperOrb.offsetWidth - margin,
      window.innerHeight - helperOrb.offsetHeight - margin
    );
    return;
  }
  applyHelperPosition(helperPosition.left, helperPosition.top, false);
}

function openHelperChat() {
  if (helperWidget.hidden || !helperForm.hidden) return;
  helperForm.hidden = false;
  helperOrb.setAttribute('aria-expanded', 'true');
  updateHelperInput();
  if (helperMessages.lastElementChild) revealHelperMessage(helperMessages.lastElementChild);
  helperInput.focus({ preventScroll: true });
  animateHelperComposer();
}

function animateHelperComposer() {
  const ease = getComputedStyle(helperForm).getPropertyValue('--ease').trim();
  if (reducedMotion.matches) {
    helperComposerAnimations = [
      helperForm.animate([{ opacity: .18 }, { opacity: 1 }], { duration: 200, easing: ease })
    ];
    return;
  }
  const width = helperForm.offsetWidth;
  const height = helperForm.offsetHeight;
  const orbWidth = helperOrb.offsetWidth;
  const orbHeight = helperOrb.offsetHeight;
  const deltaX = helperOrb.offsetLeft + orbWidth / 2 - (helperForm.offsetLeft + width / 2);
  const deltaY = helperOrb.offsetTop + orbHeight / 2 - (helperForm.offsetTop + height / 2);
  const startX = orbWidth * .35 / width;
  const startY = orbHeight * .35 / height;

  const shape = helperForm.animate([
    {
      transform: `translate(${deltaX}px, ${deltaY}px) scale(${startX}, ${startY})`,
      borderRadius: '50%',
      opacity: .25,
      easing: ease
    },
    {
      transform: `translate(${deltaX * .55}px, ${deltaY * .2}px) scale(${Math.max(startX, .2)}, .88)`,
      borderRadius: '45%',
      opacity: 1,
      offset: .42,
      easing: ease
    },
    { transform: 'none', borderRadius: '16px', opacity: 1 }
  ], { duration: 280 });
  const controls = [...helperForm.children].map((control) =>
    control.animate([{ opacity: 0 }, { opacity: 1 }], { delay: 125, duration: 125, fill: 'backwards' })
  );
  helperComposerAnimations = [shape, ...controls];
}

function closeHelperChat(restoreFocus = true) {
  helperComposerAnimations.forEach((animation) => animation.cancel());
  helperComposerAnimations = [];
  helperForm.hidden = true;
  helperMessages.hidden = true;
  helperOrb.setAttribute('aria-expanded', 'false');
  if (restoreFocus && !helperWidget.hidden) requestAnimationFrame(() => helperOrb.focus());
}

function syncHelperVisibility(viewId) {
  const allowed = !helperHiddenViews.has(viewId);
  helperWidget.hidden = !allowed;
  if (!allowed) closeHelperChat(false);
  if (allowed) requestAnimationFrame(placeHelperOrb);
}

const chatMarkdown = window.markdownit({ html: false, breaks: true, linkify: true });
const renderMarkdownImage = chatMarkdown.renderer.rules.image;
chatMarkdown.renderer.rules.image = (tokens, index, ...args) => {
  tokens[index].attrSet('loading', 'lazy');
  tokens[index].attrSet('referrerpolicy', 'no-referrer');
  return renderMarkdownImage(tokens, index, ...args);
};

function createChatMessage(role, text) {
  const message = document.createElement('div');
  message.className = `helper-message helper-message-${role}`;
  const label = document.createElement('span');
  label.className = 'helper-message-label';
  label.textContent = role === 'user' ? '你' : '助手';
  const body = document.createElement('div');
  body.className = 'chat-message-body';
  if (role === 'assistant') {
    body.classList.add('chat-markdown');
    body.innerHTML = chatMarkdown.render(text);
  } else {
    body.textContent = text;
  }
  message.append(label, body);
  return message;
}

function appendChatMessage(session, role, text, image) {
  const page = createChatMessage(role, text);
  if (image) {
    const picture = document.createElement('img');
    picture.className = 'chat-message-image';
    picture.alt = '消息附图';
    picture.src = image;
    page.insertBefore(picture, page.querySelector('.chat-message-body'));
  }
  const bubble = page.cloneNode(true);
  if (role === 'assistant') {
    page.querySelector('.helper-message-label').classList.add('visually-hidden');
    appendChatLinks(page.querySelector('.chat-message-body'));
  }
  session.pageMessages.push(page);
  session.bubbleMessages.push(bubble);
  if (activeChat === session) {
    chatMessages.append(page);
    helperMessages.append(bubble);
    chatEmpty.hidden = true;
    chatMessages.hidden = false;
    scrollChat(page, bubble);
  }
  return { page, bubble };
}

function removeChatMessage(session, page, bubble) {
  page.remove();
  bubble.remove();
  session.pageMessages = session.pageMessages.filter((node) => node !== page);
  session.bubbleMessages = session.bubbleMessages.filter((node) => node !== bubble);
  if (activeChat === session) {
    chatEmpty.hidden = session.pageMessages.length > 0;
    chatMessages.hidden = !chatEmpty.hidden;
  }
}

function showChatConfirmation(session, { request_id, todo, approved = false }) {
  const { page, bubble } = appendChatMessage(session, 'assistant', '');
  const confirmation = { requestId: request_id, approved, nodes: [page, bubble], buttons: [] };
  const decisions = approved ? [['approve', '重试保存']] : [['approve', '确认'], ['reject', '取消']];
  for (const node of confirmation.nodes) {
    const body = node.querySelector('.chat-message-body');
    body.classList.remove('chat-markdown');
    const title = document.createElement('strong');
    title.textContent = approved ? `待保存：${todo.title}` : `确认创建待办：${todo.title}`;
    const schedule = document.createElement('div');
    schedule.className = 'chat-todo-schedule';
    schedule.textContent = formatTodoSchedule(todo).join(' · ') || '未排期';
    const actions = document.createElement('div');
    actions.className = 'chat-todo-actions';
    for (const [decision, label] of decisions) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = decision === 'approve' ? 'workspace-button workspace-primary' : 'workspace-button';
      button.textContent = label;
      button.addEventListener('click', () => decideChatTodo(session, confirmation, decision));
      confirmation.buttons.push(button);
      actions.append(button);
    }
    body.append(title, schedule, actions);
  }
  session.confirmation = confirmation;
  if (activeChat === session) {
    updateChatControls();
    scrollChat(page, bubble);
  }
}

function appendChatLinks(body) {
  const cards = document.createElement('div');
  cards.className = 'chat-link-cards';
  const seen = new Set();
  for (const link of body.querySelectorAll('a[href]')) {
    if (!/^https?:\/\//i.test(link.getAttribute('href')) || !URL.canParse(link.href)) continue;
    const url = new URL(link.href);
    if (seen.has(url.href)) continue;
    seen.add(url.href);
    const card = document.createElement('a');
    card.href = url.href;
    card.target = '_blank';
    card.rel = 'noopener noreferrer';
    card.className = 'chat-link-card';
    const title = document.createElement('strong');
    title.textContent = link.textContent.trim() || url.hostname;
    const domain = document.createElement('small');
    domain.textContent = url.hostname;
    card.append(title, domain);
    cards.append(card);
  }
  if (cards.childElementCount) body.after(cards);
}

const activityToolLabels = { project_search: '查阅站内资料', web_search_tool: '搜索网页' };
const activityWorkerLabels = { jason: 'Jason', wage: 'Wage', muck: 'Muck' };
const activityToolStatuses = { running: '执行中', done: '完成', error: '失败' };

function createChatActivity(body) {
  const details = document.createElement('details');
  details.className = 'chat-progress';
  const summary = document.createElement('summary');
  summary.textContent = '正在思考...';
  const list = document.createElement('ul');
  const tools = new Map();
  list.hidden = true;
  details.append(summary, list);
  body.before(details);

  return {
    add(event) {
      if (event.kind !== 'tool') return;
      let entry = tools.get(event.id);
      if (!entry) {
        const item = document.createElement('li');
        item.className = 'chat-activity-tool';
        const heading = document.createElement('div');
        const name = document.createElement('span');
        const workerTag = event.worker ? (activityWorkerLabels[event.worker] || event.worker) + ' · ' : '';
name.textContent = workerTag + (activityToolLabels[event.name] || event.name);
        const status = document.createElement('small');
        const query = document.createElement('p');
        query.className = 'chat-activity-query';
        const sources = document.createElement('div');
        sources.className = 'chat-activity-sources';
        heading.append(name, status);
        item.append(heading, query, sources);
        list.append(item);
        list.hidden = false;
        entry = { status, query, sources };
        tools.set(event.id, entry);
      }
      entry.status.textContent = activityToolStatuses[event.status];
      entry.status.dataset.status = event.status;
      entry.query.textContent = event.query || '';
      entry.sources.replaceChildren();
      for (const source of event.sources || []) {
        if (!/^https?:\/\//i.test(source.url) || !URL.canParse(source.url)) continue;
        const link = document.createElement('a');
        link.href = source.url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.textContent = source.title || new URL(source.url).hostname;
        entry.sources.append(link);
      }
    },
    finish(interrupted = false) {
      for (const { status } of tools.values()) {
        if (status.dataset.status !== 'running') continue;
        status.textContent = '中断';
        status.dataset.status = 'error';
      }
      details.hidden = !tools.size;
      summary.textContent = `${interrupted ? '执行中断' : '执行记录'} · ${tools.size} 项`;
    }
  };
}

// Fade just the new text in a changed Markdown block. Keep earlier blocks mounted.
function renderReplyChunks(body, markup, previous) {
  const template = document.createElement('template');
  template.innerHTML = markup;
  const blocks = [...template.content.childNodes];
  blocks.forEach((block, index) => {
    const before = previous[index];
    if (before?.isEqualNode(block)) return;
    const painted = block.cloneNode(true);
    if (painted.nodeType === Node.ELEMENT_NODE && !reducedMotion.matches) {
      const priorText = before?.nodeName === block.nodeName ? before.textContent : '';
      const nextText = block.textContent;
      let prefix = 0;
      while (prefix < priorText.length && priorText[prefix] === nextText[prefix]) prefix++;
      const walker = document.createTreeWalker(painted, NodeFilter.SHOW_TEXT);
      const additions = [];
      while (walker.nextNode()) {
        const text = walker.currentNode;
        if (prefix < text.length) additions.push([text, prefix]);
        prefix = Math.max(0, prefix - text.length);
      }
      for (const [text, offset] of additions) {
        const tail = offset ? text.splitText(offset) : text;
        if (!tail.textContent.trim()) continue;
        const span = document.createElement('span');
        span.className = 'chat-reply-chunk';
        tail.replaceWith(span);
        span.append(tail);
      }
    }
    const existing = body.childNodes[index];
    if (existing) existing.replaceWith(painted);
    else body.append(painted);
  });
  while (body.childNodes.length > blocks.length) body.lastChild.remove();
  return blocks;
}

function scrollChat(page, bubble) {
  revealHelperMessage(bubble);
  chatMessages.scrollTop = chatMessages.scrollHeight;
}

function chatIsBusy(session) {
  return Boolean(session.turn || session.changingModel || session.loading || deletingThreads.has(session.threadId));
}

function updateChatControls() {
  updateHelperInput();
  const waiting = chatIsBusy(activeChat);
  chatSubmit.disabled = waiting || Boolean(activeChat.confirmation) ||
    (!chatInput.value.trim() && !chatImageData);
  chatImageAdd.disabled = waiting;
  chatImageRemove.disabled = waiting;
  chatVoice.disabled = !chatRecognition || waiting;
  chatModel.disabled = waiting || Boolean(activeChat.confirmation);
  for (const button of activeChat.confirmation?.buttons ?? []) button.disabled = waiting;
  for (const button of chatThreads.querySelectorAll('[data-chat-delete]')) {
    const id = button.dataset.chatDelete;
    button.disabled = Boolean(chatsByThreadId.get(id)?.turn) || deletingThreads.has(id);
  }
}

function renderChatThreads() {
  chatThreads.replaceChildren();
  const query = chatSearch.value.trim().toLowerCase();
  const showArchived = chatArchive.getAttribute('aria-pressed') === 'true';
  const entries = [
    ...Array.from(pendingChats, (session) => ({ id: null, session, title: session.title })),
    ...threadIds.map((id, index) => ({
      id, session: chatsByThreadId.get(id), title: threadTitles[id] || `会话 ${index + 1}`,
    })),
  ];
  for (const [index, { id, session, title }] of entries.entries()) {
    if (archivedThreads.has(id) !== showArchived || !title.toLowerCase().includes(query)) continue;
    const row = document.createElement('div');
    row.className = 'assistant-thread-row';
    const face = document.createElement('div');
    face.className = 'assistant-thread-face swipe-face';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'assistant-thread-link';
    button.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 5.5A1.5 1.5 0 0 1 5.5 4h9A1.5 1.5 0 0 1 16 5.5v6a1.5 1.5 0 0 1-1.5 1.5H9l-3.5 3v-3A1.5 1.5 0 0 1 4 11.5z"></path></svg>';
    const label = document.createElement('span');
    label.textContent = title;
    button.title = title;
    button.append(label);
    if (session === activeChat) button.setAttribute('aria-current', 'true');
    if (session?.turn || session?.failed) {
      const state = document.createElement('span');
      state.className = 'assistant-thread-state';
      state.textContent = session.turn ? '正在回复' : '回复失败';
      button.append(state);
    }
    const actionError = threadActionErrors.get(id);
    if (actionError) {
      const state = document.createElement('span');
      state.className = 'assistant-thread-state';
      state.textContent = '操作失败';
      state.title = actionError;
      state.setAttribute('aria-label', `操作失败：${actionError}`);
      button.append(state);
    }
    button.addEventListener('click', () => id ? loadChatThread(id) : openChatSession(session));
    if (!id && !session.failed) {
      face.append(button);
      row.append(face);
      chatThreads.append(row);
      continue;
    }
    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'todo-action todo-more';
    toggle.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5 10h.01m4.99 0h.01m4.99 0h.01"></path></svg>';
    toggle.setAttribute('aria-label', `${title}的操作`);
    const actions = document.createElement('div');
    actions.className = 'todo-actions';
    actions.id = id ? `chat-actions-${id}` : `chat-actions-pending-${index}`;
    toggle.setAttribute('aria-controls', actions.id);
    const archive = document.createElement('button');
    archive.type = 'button';
    archive.className = 'todo-action';
    archive.textContent = showArchived ? '恢复' : '归档';
    archive.addEventListener('click', async () => {
      const currentAccount = account;
      const view = chatView;
      archive.disabled = true;
      try {
        await requestApi(`/api/chat/${id}`, {
          method: 'PATCH', body: { archived: !showArchived }, chatAccount: currentAccount.user_id
        });
        if (account !== currentAccount) return;
        chatThreadRevision++;
        if (showArchived) archivedThreads.delete(id);
        else archivedThreads.add(id);
        threadActionErrors.delete(id);
        renderChatThreads();
        if (view === chatView) chatArchive.focus();
      } catch (error) {
        if (account !== currentAccount) return;
        reportChatThreadActionError(id, error);
      } finally {
        archive.disabled = false;
      }
    });
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'todo-action';
    remove.textContent = '删除';
    if (id) remove.dataset.chatDelete = id;
    remove.addEventListener('click', async () => {
      const currentAccount = account;
      const view = chatView;
      if ((id ? chatsByThreadId.get(id) : session)?.turn || deletingThreads.has(id)) return;
      if (!window.confirm(`删除会话「${title}」？删除后无法恢复。`)) return;
      if (!id) {
        pendingChats.delete(session);
        if (activeChat === session) loadChatThread(null);
        else renderChatThreads();
        return;
      }
      deletingThreads.add(id);
      updateChatControls();
      try {
        await requestApi(`/api/chat/${id}`, { method: 'DELETE', chatAccount: currentAccount.user_id });
        if (account !== currentAccount) return;
        threadIds = threadIds.filter((item) => item !== id);
        delete threadTitles[id];
        archivedThreads.delete(id);
        threadActionErrors.delete(id);
        chatThreadRevision++;
        chatsByThreadId.delete(id);
        if (activeChat.threadId === id) loadChatThread(null);
        else renderChatThreads();
        if (view === chatView) chatArchive.focus();
      } catch (error) {
        if (account !== currentAccount) return;
        reportChatThreadActionError(id, error);
      } finally {
        if (account === currentAccount) {
          deletingThreads.delete(id);
          updateChatControls();
        }
      }
    });
    if (id) actions.append(archive);
    actions.append(remove);
    face.append(button, toggle);
    row.append(face, actions);
    bindSwipeRow(row, face, button, toggle, actions);
    chatThreads.append(row);
  }
  chatSearchEmpty.textContent = query ? '没有匹配的会话' : '没有已归档的会话';
  chatSearchEmpty.hidden = (!query && !showArchived) || chatThreads.childElementCount > 0;
  updateChatControls();
}

function reportChatThreadActionError(id, error) {
  if (error.status === 401) {
    applyAccount({ authenticated: false });
    return;
  }
  threadActionErrors.set(id, error.message);
  if (activeChat.threadId === id && !activeChat.turn) setChatStatus(activeChat, error.message);
  renderChatThreads();
}

async function syncChatThreads(currentAccount, selection = 'keep') {
  if (!currentAccount) return;
  const revision = ++chatThreadRevision;
  const view = chatView;
  const userId = currentAccount.user_id;
  const archiveKey = `introduceai.archived.${userId}`;
  try {
    const threads = await requestApi('/api/chat', { chatAccount: userId });
    if (account !== currentAccount || revision !== chatThreadRevision) return;
    const legacy = new Set(JSON.parse(localStorage.getItem(archiveKey) || '[]'));
    for (const thread of threads) {
      if (account !== currentAccount || revision !== chatThreadRevision) return;
      if (thread.archived !== null || !legacy.has(thread.id)) continue;
      await requestApi(`/api/chat/${thread.id}`, {
        method: 'PATCH', body: { archived: true }, chatAccount: userId
      });
      thread.archived = true;
    }
    if (account !== currentAccount || revision !== chatThreadRevision) return;
    localStorage.removeItem(archiveKey);
    const remoteIds = new Set(threads.map(({ id }) => id));
    const localIds = [...chatsByThreadId.values()]
      .filter(({ threadId, turn, failed }) => (turn || failed) && !remoteIds.has(threadId))
      .map(({ threadId }) => threadId);
    threadIds = [...localIds, ...remoteIds];
    threadTitles = {
      ...Object.fromEntries(localIds.map((id) => [id, threadTitles[id]])),
      ...Object.fromEntries(threads.map((thread) => [thread.id, thread.title])),
    };
    threadModels = Object.fromEntries(threads.map(({ id, model }) => [id, model || '']));
    if (activeChat.threadId in threadModels && !chatIsBusy(activeChat)) {
      activeChat.model = threadModels[activeChat.threadId];
      showChatModel();
    }
    archivedThreads = new Set([
      ...localIds.filter((id) => archivedThreads.has(id)),
      ...threads.filter((thread) => thread.archived).map((thread) => thread.id),
    ]);
    const sameView = view === chatView;
    if (selection === 'restore' && sameView && !activeChat.turn && !activeChat.failed && !activeChat.threadId) {
      const lastThread = sessionStorage.getItem(`introduceai.thread.${userId}`);
      chatArchive.setAttribute('aria-pressed', String(archivedThreads.has(lastThread)));
      loadChatThread(lastThread);
    } else if (selection === 'reconcile' && sameView && activeChat.threadId && !threadIds.includes(activeChat.threadId)) {
      loadChatThread(null);
    } else {
      renderChatThreads();
    }
  } catch (error) {
    if (account !== currentAccount || revision !== chatThreadRevision) return;
    if (error.status === 401) applyAccount({ authenticated: false });
    else if (selection !== 'keep' && view === chatView && !chatIsBusy(activeChat) && !activeChat.failed) {
      setChatStatus(activeChat, error.message);
    }
  }
}

function createChatSession(threadId = null) {
  return {
    threadId, title: '', model: threadModels[threadId] || '', changingModel: false, pageMessages: [], bubbleMessages: [], confirmation: null,
    status: '', turn: null, failed: false, loading: false, loaded: !threadId,
  };
}

function chatTitle(text) {
  return [...text.replace(/\s+/g, ' ').trim()].slice(0, 80).join('');
}

function setChatStatus(session, status) {
  session.status = status;
  if (activeChat === session) chatStatus.textContent = status;
}

function showChatModel() {
  for (const option of chatModel.querySelectorAll('[data-saved-model]')) option.remove();
  const selected = activeChat.model;
  if (selected && ![...chatModel.options].some((option) => option.value === selected)) {
    const option = new Option(selected, selected);
    option.dataset.savedModel = '';
    chatModel.add(option);
  }
  chatModel.value = selected;
}

async function loadChatModels(currentAccount) {
  const revision = ++chatModelRevision;
  if (!currentAccount) {
    chatModel.replaceChildren();
    chatModel.hidden = true;
    return;
  }
  try {
    const catalog = await requestApi('/api/chat/models', { chatAccount: currentAccount.user_id });
    if (revision !== chatModelRevision) return;
    const label = catalog.custom_model || catalog.pool_current || '默认模型';
    chatModel.replaceChildren(new Option(label, ''), ...catalog.models.map((id) => new Option(id, id)));
    showChatModel();
    chatModel.hidden = false;
    updateChatControls();
  } catch (error) {
    if (revision === chatModelRevision) setChatStatus(activeChat, error.message);
  }
}

chatModel.addEventListener('change', async () => {
  const session = activeChat;
  const currentAccount = account;
  const model = chatModel.value;
  if (!currentAccount || model === session.model || chatIsBusy(session) || session.confirmation) return;
  if (!session.threadId) {
    session.model = model;
    return;
  }
  session.changingModel = true;
  setChatStatus(session, '正在压缩上下文并切换模型…');
  updateChatControls();
  try {
    await requestApi('/api/chat/' + session.threadId, {
      method: 'PATCH', body: { model }, chatAccount: currentAccount.user_id,
    });
    if (account !== currentAccount) return;
    session.model = model;
    threadModels[session.threadId] = model;
    syncChatThreads(currentAccount);
    setChatStatus(session, '');
  } catch (error) {
    if (account === currentAccount) setChatStatus(session, error.message);
  } finally {
    session.changingModel = false;
    if (activeChat === session) showChatModel();
    updateChatControls();
  }
});

function registerThread(session, id) {
  if (!id || session.threadId) return;
  session.threadId = id;
  pendingChats.delete(session);
  // A history refresh can discover the server ID before the stream delivers it.
  const known = chatsByThreadId.get(id);
  const owner = known?.turn || known?.failed ? known : session;
  chatsByThreadId.set(id, owner);
  if (!threadIds.includes(id)) threadIds.unshift(id);
  if (session.title && !threadTitles[id]) threadTitles[id] = session.title;
  if (activeChat === session || activeChat === known) {
    if (activeChat !== owner) {
      activeChat.loading = false;
      chatView++;
      activeChat = owner;
      mountChatMessages(owner);
      setChatStatus(owner, owner.status);
    }
    sessionStorage.setItem(`introduceai.thread.${account.user_id}`, id);
  }
  renderChatThreads();
}

function setChatImage(data, name) {
  chatImageData = data;
  chatImagePreview.src = data;
  chatImageName.textContent = name;
  chatAttachment.hidden = false;
}

function clearChatImage() {
  chatImage.value = '';
  chatImageData = '';
  chatImagePreview.removeAttribute('src');
  chatImageName.textContent = '';
  chatAttachment.hidden = true;
  updateChatControls();
}

function loadChatThread(id, remember = true) {
  const session = chatsByThreadId.get(id) || createChatSession(id);
  if (id) chatsByThreadId.set(id, session);
  return openChatSession(session, remember);
}

function mountChatMessages(session) {
  chatMessages.replaceChildren(...session.pageMessages);
  helperMessages.replaceChildren(...session.bubbleMessages);
  chatMessages.hidden = session.pageMessages.length === 0;
  chatEmpty.hidden = !chatMessages.hidden;
  if (!chatMessages.hidden) scrollChat(chatMessages.lastElementChild, helperMessages.lastElementChild);
}

async function openChatSession(session, remember = true) {
  const previous = activeChat;
  if (session === previous && (session.loaded || session.loading)) return;

  if (previous !== session) {
    previous.loading = false;
    if (previous.threadId && !previous.turn && !previous.changingModel && !previous.failed) chatsByThreadId.delete(previous.threadId);
  }
  activeChat = session;
  showChatModel();
  const currentAccount = account;
  const view = ++chatView;
  const isCurrentView = () => account === currentAccount && view === chatView;
  const id = session.threadId;
  if (currentAccount && remember) {
    const key = `introduceai.thread.${currentAccount.user_id}`;
    if (id) sessionStorage.setItem(key, id);
    else sessionStorage.removeItem(key);
  }

  mountChatMessages(session);
  chatInput.value = '';
  clearChatImage();
  chatRecognition?.abort();
  helperInput.value = '';
  session.loading = Boolean(id && !session.loaded);
  setChatStatus(session, session.loading ? '正在读取会话…' : session.status);
  renderChatThreads();
  if (!session.loading) return;

  try {
    const confirmation = await waitForChatConfirmation(id, currentAccount, view);
    if (!isCurrentView()) return;
    const messages = await requestApi(`/api/chat/${id}`, { chatAccount: currentAccount.user_id });
    if (!isCurrentView()) return;
    if (!threadIds.includes(id)) {
      if (!messages.length && !confirmation) {
        loadChatThread(null);
        return;
      }
      threadIds.unshift(id);
      threadTitles[id] = chatTitle(messages.find((message) => message.role === 'user')?.text || '');
    }
    for (const message of messages) {
      const { page, bubble } = appendChatMessage(session, message.role, message.text, message.image);
      if (!message.activity?.length) continue;
      for (const node of [page, bubble]) {
        const activity = createChatActivity(node.querySelector('.chat-message-body'));
        for (const event of message.activity) activity.add(event);
        activity.finish();
      }
    }
    session.loaded = true;
    if (confirmation) showChatConfirmation(session, confirmation);
    renderChatThreads();
    setChatStatus(session, '');
  } catch (error) {
    if (!isCurrentView()) return;
    if (error.status === 401) applyAccount({ authenticated: false });
    else setChatStatus(session, error.message);
  } finally {
    if (isCurrentView()) {
      session.loading = false;
      updateChatControls();
    }
  }
}

function getChatConfirmation(id, currentAccount) {
  return requestApi(`/api/chat/${id}/todo-confirmation`, { chatAccount: currentAccount.user_id });
}

async function waitForChatConfirmation(id, currentAccount, view) {
  const deadline = Date.now() + 30_000;
  while (view === chatView) {
    try {
      return await getChatConfirmation(id, currentAccount);
    } catch (error) {
      // A busy thread is transient: keep waiting while this view is current,
      // then treat the thread as having no pending confirmation instead of failing.
      if (error.status !== 409) throw error;
      if (Date.now() >= deadline) return null;
      await new Promise((resolve) => setTimeout(resolve, 750));
    }
  }
  return null;
}

async function sendChat(input) {
  const session = activeChat;
  const requestedView = chatView;
  if (accountReady) await accountReady;
  if (requestedView !== chatView || chatIsBusy(session) || session.confirmation) return;
  const text = input.value.trim();
  const image = input === chatInput ? chatImageData : '';
  const imageName = image ? chatImageName.textContent : '';
  if (!text && !image) return;
  if (!account) {
    document.querySelector('.account-link[href="#sign-in"]').click();
    return;
  }

  if (input === chatInput) {
    chatRecognition?.abort();
    if (image) clearChatImage();
  }
  input.value = '';
  if (!session.threadId) {
    session.title = chatTitle(text) || '图片会话';
    pendingChats.add(session);
  }
  const { page } = appendChatMessage(session, 'user', text, image);
  page.classList.add('is-just-sent');
  const payload = { message: text, thread_id: session.threadId,
    ...(!session.threadId && { model: session.model }), ...(image && { image }) };
  await runChatTurn(session, payload, { input, imageName });
}

function decideChatTodo(session, confirmation, decision) {
  if (!account || activeChat !== session || !session.threadId ||
      session.confirmation !== confirmation || chatIsBusy(session)) return;
  runChatTurn(session, {
    thread_id: session.threadId,
    todo_decision: { request_id: confirmation.requestId, decision }
  });
}

async function runChatTurn(session, payload, { input, imageName } = {}) {
  const currentAccount = account;
  const turn = {};
  const ownsTurn = () => account === currentAccount && session.turn === turn;
  const isVisible = () => ownsTurn() && activeChat === session;
  session.turn = turn;
  session.loaded = true;
  session.failed = false;
  setChatStatus(session, '');
  renderChatThreads();
  const reply = appendChatMessage(session, 'assistant', '');
  const bodies = [reply.page.querySelector('.chat-message-body'), reply.bubble.querySelector('.chat-message-body')];
  const activities = bodies.map(createChatActivity);
  scrollChat(reply.page, reply.bubble);
  // Sample the reading position before adding content changes the scroll height.
  const followOutput = (update) => {
    const nearEnd = (pane) => pane.scrollHeight - pane.scrollTop - pane.clientHeight <= 40;
    const followPage = isVisible() && nearEnd(chatMessages);
    const followBubble = isVisible() && nearEnd(helperMessages);
    update();
    if (followPage) chatMessages.scrollTop = chatMessages.scrollHeight;
    if (followBubble) revealHelperMessage(reply.bubble);
  };
  for (const [message, pane] of [[reply.page, chatMessages], [reply.bubble, helperMessages]]) {
    message.querySelector('.chat-progress').addEventListener('toggle', (event) => {
      if (event.target.open && isVisible() && message === pane.lastElementChild) {
        pane.scrollTop = pane.scrollHeight;
      }
    });
  }
  let pending = '';
  let timer;
  let answer = '';
  let blocks = [];
  const drain = () => {
    timer = undefined;
    if (!ownsTurn() || !pending) return;
    // Pace by text length even when the verifier delivers the whole reply in one event.
    let size = reducedMotion.matches ? pending.length : Math.max(22, Math.ceil(pending.length / 16));
    if (size < pending.length && /[\uD800-\uDBFF]/.test(pending[size - 1])) size++;
    answer += pending.slice(0, size);
    pending = pending.slice(size);
    const markup = chatMarkdown.render(answer);
    followOutput(() => {
      blocks = renderReplyChunks(bodies[0], markup, blocks);
      bodies[1].innerHTML = markup;
    });
    timer = setTimeout(drain, 145);
  };
  const clearConfirmation = () => {
    removeChatMessage(session, ...session.confirmation.nodes);
    session.confirmation = null;
  };
  try {
    const terminal = await streamChat(payload, (event) => {
      if (!ownsTurn()) return;
      if (event.type === 'start') registerThread(session, event.thread_id);
      if (event.type === 'activity') followOutput(() => {
        for (const activity of activities) activity.add(event);
      });
      if (event.type === 'delta') {
        for (const activity of activities) activity.finish();
        pending += event.text;
        if (timer === undefined) drain();
      }
    }, currentAccount.user_id);
    while (timer !== undefined) {
      await new Promise((resolve) => setTimeout(resolve, 18));
    }
    if (!ownsTurn()) return;
    for (const activity of activities) activity.finish();
    if (session.confirmation) clearConfirmation();
    if (terminal.todo_created === true) loadTodos();
    followOutput(() => appendChatLinks(bodies[0]));
    if (terminal.type === 'todo_confirmation') {
      registerThread(session, terminal.thread_id);
      if (!answer && !bodies.some((body) => body.childElementCount)) {
        removeChatMessage(session, reply.page, reply.bubble);
      }
      showChatConfirmation(session, terminal);
    }
    syncChatThreads(currentAccount);
  } catch (error) {
    if (!ownsTurn()) return;
    if (error.status === 401) {
      applyAccount({ authenticated: false });
      document.querySelector('.account-link[href="#sign-in"]').click();
      return;
    }
    session.failed = true;
    if (isVisible() && input) {
      if (!input.value) input.value = payload.message;
      if (payload.image && !chatImageData) setChatImage(payload.image, imageName);
    }
    for (const activity of activities) activity.finish(true);
    const trace = error.traceId ? `\n追踪 ID ${error.traceId}` : '';
    for (const body of bodies) {
      const notice = document.createElement('div');
      notice.textContent = error.message + trace;
      body.append(notice);
    }
    setChatStatus(session, error.message);
    if (session.confirmation && [404, 409, 500].includes(error.status)) {
      try {
        const latest = await getChatConfirmation(session.threadId, currentAccount);
        if (!ownsTurn() || (!latest && error.status === 500)) return;
        if (latest?.request_id === session.confirmation.requestId &&
            Boolean(latest.approved) === session.confirmation.approved) return;
        clearConfirmation();
        if (latest) showChatConfirmation(session, latest);
      } catch (lookupError) {
        if (!ownsTurn()) return;
        if (lookupError.status === 401) applyAccount({ authenticated: false });
        if (lookupError.status === 404) clearConfirmation();
      }
    }
  } finally {
    clearTimeout(timer);
    pending = '';
    if (ownsTurn()) {
      session.turn = null;
      if (activeChat !== session && !session.failed && chatsByThreadId.get(session.threadId) === session) {
        chatsByThreadId.delete(session.threadId);
      }
      renderChatThreads();
    }
  }
}

function applyAccount(session) {
  const nextAccount = session.authenticated ? session : null;
  if (account?.user_id !== nextAccount?.user_id) {
    chatsByThreadId.clear();
    pendingChats.clear();
    threadActionErrors.clear();
    deletingThreads.clear();
    account = nextAccount;
    chatThreadRevision++;
    threadIds = [];
    threadTitles = {};
    threadModels = {};
    archivedThreads = new Set();
    chatArchive.setAttribute('aria-pressed', 'false');
    chatSearch.value = '';
    loadChatThread(null, false);
    syncChatThreads(account, 'restore');
  }
  document.querySelectorAll('.account-link[href="#sign-in"], .account-link[href="#sign-up"]')
    .forEach((link) => { link.hidden = Boolean(account); });
  document.querySelector('[data-auth-logout]').hidden = !account;
  document.dispatchEvent(new Event('accountchange'));
  loadChatModels(account);
}

window.addEventListener('focus', async () => {
  const currentAccount = account;
  if (accountReady) return;
  const session = await requestApi('/api/auth/session').catch(() => null);
  if (!session || account !== currentAccount) return;
  if (session.user_id !== account?.user_id) applyAccount(session);
  else syncChatThreads(account, 'reconcile');
});

function placeHelperChat() {
  helperMessages.hidden = helperForm.hidden || !helperMessages.firstElementChild;
  if (helperWidget.hidden || helperForm.hidden) return;

  const bounds = helperViewport();
  const orbLeft = Number.parseFloat(helperOrb.style.left);
  const orbTop = Number.parseFloat(helperOrb.style.top);
  const orbBottom = orbTop + helperOrb.offsetHeight;
  const gap = 8;
  const center = orbLeft + helperOrb.offsetWidth / 2;
  const above = Math.max(0, orbTop - gap - bounds.top);
  const below = Math.max(0, bounds.bottom - orbBottom - gap);
  const availableWidth = Math.max(1, bounds.right - bounds.left);
  const composerWidth = Math.min(448, availableWidth);
  helperForm.style.width = `${composerWidth}px`;
  helperForm.style.setProperty('--helper-input-height', `${Math.max(40, Math.min(120, Math.max(above, below) - 12))}px`);
  const composerHeight = helperForm.offsetHeight;
  const composerBelow = below >= composerHeight || below >= above;
  const preferredTop = composerBelow ? orbBottom + gap : orbTop - gap - composerHeight;
  const composerTop = Math.max(bounds.top, Math.min(bounds.bottom - composerHeight, preferredTop));
  helperForm.style.left = `${Math.max(bounds.left, Math.min(bounds.right - composerWidth, center - composerWidth / 2))}px`;
  helperForm.style.top = `${composerTop}px`;
  if (helperMessages.hidden) return;

  const chatAbove = composerBelow ? orbTop - gap : composerTop - gap;
  const chatBelow = composerBelow ? composerTop + composerHeight + gap : orbBottom + gap;
  const roomAbove = Math.max(0, chatAbove - bounds.top);
  const roomBelow = Math.max(0, bounds.bottom - chatBelow);
  const chatOnTop = roomAbove >= roomBelow;
  helperMessages.style.maxWidth = `${Math.min(448, availableWidth)}px`;
  helperMessages.style.maxHeight = `${Math.min(352, Math.max(roomAbove, roomBelow))}px`;
  const chatWidth = helperMessages.offsetWidth;
  helperMessages.style.left = `${Math.max(bounds.left, Math.min(bounds.right - chatWidth, center - chatWidth / 2))}px`;
  helperMessages.style.top = `${chatOnTop ? chatAbove - helperMessages.offsetHeight : chatBelow}px`;
}

function revealHelperMessage(message) {
  placeHelperChat();
  if (helperMessages.hidden) return;
  helperMessages.scrollTop = helperMessages.scrollHeight;
}

function updateHelperInput() {
  helperInput.style.height = 'auto';
  if (helperInput.value) helperInput.style.height = `${helperInput.scrollHeight}px`;
  helperSubmit.disabled = Boolean(activeChat.confirmation) || chatIsBusy(activeChat) ||
    !helperInput.value.trim();
  placeHelperChat();
}

function initHelperWidget() {
  placeHelperOrb();

  helperOrb.addEventListener('pointerdown', (event) => {
    if (event.button !== 0 || !event.isPrimary) return;
    event.preventDefault();
    suppressHelperClick = false;
    helperDrag = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      originX: helperOrb.offsetLeft,
      originY: helperOrb.offsetTop,
      moved: false
    };
    helperOrb.setPointerCapture(event.pointerId);
  });

  helperOrb.addEventListener('pointermove', (event) => {
    if (!helperDrag || helperDrag.pointerId !== event.pointerId) return;
    const deltaX = event.clientX - helperDrag.startX;
    const deltaY = event.clientY - helperDrag.startY;
    if (!helperDrag.moved && Math.hypot(deltaX, deltaY) <= 4) return;
    helperDrag.moved = true;
    if (helperForm.hidden) {
      helperWidget.dataset.dragging = 'true';
      const angle = Math.atan2(deltaY, deltaX);
      const stretch = 1 + Math.min(.055, Math.hypot(deltaX, deltaY) / 1000);
      cloudShape.style.transform = `rotate(${angle}rad) scale(${stretch}, ${1 / stretch}) rotate(${-angle}rad)`;
      applyHelperPosition(helperDrag.originX + deltaX, helperDrag.originY + deltaY);
    }
  });

  function endHelperDrag(event) {
    if (!helperDrag || helperDrag.pointerId !== event.pointerId) return;
    cloudShape.style.transform = '';
    suppressHelperClick = helperDrag.moved;
    if (helperOrb.hasPointerCapture(event.pointerId)) helperOrb.releasePointerCapture(event.pointerId);
    helperWidget.dataset.dragging = 'false';
    helperDrag = null;
    placeHelperChat();
  }

  helperOrb.addEventListener('pointerup', endHelperDrag);
  helperOrb.addEventListener('pointercancel', endHelperDrag);
  helperOrb.addEventListener('lostpointercapture', endHelperDrag);
  helperOrb.addEventListener('dragstart', (event) => event.preventDefault());
  helperOrb.addEventListener('click', (event) => {
    if (suppressHelperClick && event.detail > 0) {
      event.preventDefault();
      suppressHelperClick = false;
      return;
    }
    if (helperForm.hidden) openHelperChat();
    else closeHelperChat(event.detail === 0);
  });

  document.addEventListener('click', (event) => {
    if (helperForm.hidden || helperWidget.contains(event.target)) return;
    closeHelperChat(false);
  });

  helperWidget.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !helperForm.hidden) {
      event.preventDefault();
      closeHelperChat();
    }
  });

  helperInput.addEventListener('input', updateHelperInput);
  helperInput.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    helperForm.requestSubmit();
  });

  helperForm.addEventListener('submit', (event) => {
    event.preventDefault();
    sendChat(helperInput);
  });

  window.addEventListener('resize', placeHelperOrb, { passive: true });
  window.visualViewport?.addEventListener('resize', placeHelperOrb, { passive: true });
  window.visualViewport?.addEventListener('scroll', placeHelperOrb, { passive: true });
}

initHelperWidget();
chatSearch.addEventListener('input', renderChatThreads);
chatImageAdd.addEventListener('click', () => chatImage.click());
chatImageRemove.addEventListener('click', () => {
  clearChatImage();
  chatImageAdd.focus();
});
chatImage.addEventListener('change', () => {
  const file = chatImage.files[0];
  if (!file) return;
  if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type) || file.size > 4 * 1024 * 1024) {
    chatImage.value = '';
    chatStatus.textContent = '请选择不超过 4 MB 的 PNG、JPEG 或 WebP 图片。';
    return;
  }
  const reader = new FileReader();
  reader.addEventListener('load', () => {
    if (chatImage.files[0] !== file) return;
    setChatImage(reader.result, file.name);
    chatStatus.textContent = '';
    updateChatControls();
    chatInput.focus();
  });
  reader.addEventListener('error', () => {
    if (chatImage.files[0] === file) chatStatus.textContent = '无法读取图片，请重新选择。';
  });
  reader.readAsDataURL(file);
});
if (chatRecognition) {
  chatRecognition.lang = 'zh-CN';
  chatRecognition.addEventListener('start', () => {
    chatVoice.setAttribute('aria-pressed', 'true');
    chatStatus.textContent = '正在聆听…';
  });
  chatRecognition.addEventListener('result', (event) => {
    const transcript = event.results[0][0].transcript.trim();
    chatInput.value = [chatInput.value.trimEnd(), transcript].filter(Boolean).join(' ').slice(0, chatInput.maxLength);
    updateChatControls();
  });
  chatRecognition.addEventListener('error', (event) => {
    if (event.error !== 'aborted') chatStatus.textContent = '语音输入不可用，请检查麦克风权限后重试。';
  });
  chatRecognition.addEventListener('end', () => {
    chatVoice.setAttribute('aria-pressed', 'false');
    if (chatStatus.textContent === '正在聆听…') chatStatus.textContent = '';
  });
  chatVoice.addEventListener('click', () => {
    if (chatVoice.getAttribute('aria-pressed') === 'true') chatRecognition.stop();
    else {
      try { chatRecognition.start(); }
      catch { chatStatus.textContent = '语音输入正在启动，请稍候。'; }
    }
  });
} else {
  chatVoice.title = '当前浏览器不支持语音输入';
}
chatNew.addEventListener('click', () => {
  chatSearch.value = '';
  chatArchive.setAttribute('aria-pressed', 'false');
  loadChatThread(null);
  chatInput.focus();
});
chatArchive.addEventListener('click', () => {
  const showArchived = chatArchive.getAttribute('aria-pressed') === 'true';
  chatArchive.setAttribute('aria-pressed', String(!showArchived));
  renderChatThreads();
});
updateChatControls();
chatForm.addEventListener('pointerdown', () => chatForm.classList.add('composer-pointer-focus'));
chatSearch.closest('.assistant-search').addEventListener('pointerdown', () => chatSearch.classList.add('search-pointer-focus'));
document.addEventListener('keydown', (event) => {
  if (event.key === 'Tab') {
    chatForm.classList.remove('composer-pointer-focus');
    chatSearch.classList.remove('search-pointer-focus');
  }
});
chatForm.addEventListener('submit', (event) => {
  event.preventDefault();
  sendChat(chatInput);
});
chatInput.addEventListener('input', updateChatControls);
chatInput.addEventListener('keydown', (event) => {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  chatForm.requestSubmit();
});

function setCurrentMarker(group, target, animate) {
  const marker = group.querySelector('.nav-indicator');
  const previous = marker.hidden ? null : marker.getBoundingClientRect();
  const oldStyle = previous ? getComputedStyle(marker) : null;
  const previousOpacity = oldStyle ? Number(oldStyle.opacity) : 0;

  if (!target) {
    marker.hidden = true;
    return;
  }

  marker.style.left = target.offsetLeft + 'px';
  marker.style.top = target.offsetTop + 'px';
  marker.style.width = target.offsetWidth + 'px';
  marker.style.height = target.offsetHeight + 'px';
  marker.toggleAttribute('data-current', target.hasAttribute('aria-current'));
  marker.hidden = false;

  if (!animate || !previous || reducedMotion.matches) return;

  const next = marker.getBoundingClientRect();
  const from = `translate(${previous.left - next.left}px, ${previous.top - next.top}px) scale(${previous.width / next.width}, ${previous.height / next.height})`;
  marker.animate(
    [
      { transform: from, opacity: previousOpacity },
      { transform: 'none', opacity: 1 }
    ],
    { duration: 220, easing: 'cubic-bezier(.22, 1, .36, 1)' }
  );
}

function wireProjectNavigation(group) {
  const marker = document.createElement('li');
  marker.className = 'nav-indicator';
  marker.setAttribute('aria-hidden', 'true');
  marker.hidden = true;
  group.prepend(marker);

  let hovered = null;
  group.addEventListener('pointerover', (event) => {
    if (event.pointerType !== 'mouse') return;
    const row = event.target.closest('li');
    hovered = row?.parentElement === group ? row.querySelector('.project-link') : null;
    setCurrentMarker(group, hovered ?? group.querySelector('[aria-current="page"]'), true);
  });
  group.addEventListener('pointerleave', (event) => {
    if (event.pointerType !== 'mouse') return;
    hovered = null;
    setCurrentMarker(group, group.querySelector('[aria-current="page"]'), true);
  });

  return (animate = false) => {
    const current = group.querySelector('[aria-current="page"]');
    setCurrentMarker(group, hovered ?? current, animate);
  };
}

const syncProjectNavigation = wireProjectNavigation(document.querySelector('.stuff-list'));

function showView(scroll = false) {
  const view = panels.find((panel) => `#${panel.id}` === location.hash) ?? panels[0];
  for (const panel of panels) panel.hidden = panel !== view;
  for (const link of links) {
    if (link.dataset.leisureGame) continue;
    if (link.dataset.view === view.id) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  document.title = view.id === 'home'
    ? 'livresse | Websites'
    : `${view.querySelector('h1')?.textContent ?? view.getAttribute('aria-label')} | livresse`;
  if (scroll) window.scrollTo(0, 0);
  syncProjectNavigation(scroll);
  syncHelperVisibility(view.id);
  if (view.id === 'assistant') chatMessages.scrollTop = chatMessages.scrollHeight;
  document.dispatchEvent(new Event('viewchange'));
}

window.addEventListener('hashchange', () => showView(true));
if (!location.hash) history.replaceState(null, '', '#home');
showView(false);
const projectPanel = document.querySelector('#project-panel');
const projectOpen = document.querySelector('[data-project-open]');

function setLeisureGame(game) {
  const links = [...document.querySelectorAll('[data-leisure-game]')];
  const frames = [...document.querySelectorAll('[data-leisure-frame]')];
  if (!links.length || !frames.length) return;
  for (const link of links) {
    if (link.dataset.leisureGame === game) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  for (const frame of frames) {
    frame.classList.toggle('is-active', frame.dataset.leisureFrame === game);
    if (frame.dataset.leisureFrame === game) frame.src = frame.src;
  }
}

document.addEventListener('click', (event) => {
  const link = event.target.closest('[data-leisure-game]');
  if (!link) return;
  event.preventDefault();
  setLeisureGame(link.dataset.leisureGame);
});

function openProjectPanel() {
  if (projectPanel.open) return;
  projectPanel.showModal();
  projectOpen.setAttribute('aria-expanded', 'true');
}

function closeProjectPanel(restoreFocus = true) {
  if (!projectPanel.open) return;
  projectPanel.close();
  projectOpen.setAttribute('aria-expanded', 'false');
  if (restoreFocus) projectOpen.focus();
}

projectOpen.addEventListener('click', openProjectPanel);
projectPanel.addEventListener('click', (event) => {
  if (event.target === projectPanel) closeProjectPanel();
});
projectPanel.addEventListener('close', () => {
  projectOpen.setAttribute('aria-expanded', 'false');
});
for (const link of projectPanel.querySelectorAll('a')) {
  link.addEventListener('click', () => closeProjectPanel(false));
}
const navShell = document.querySelector('[data-nav-shell]');
const navViewport = document.querySelector('[data-nav-scroll]');
let navDrag = null;
let navTargetScroll = navViewport.scrollLeft;
let navAnimationFrame = 0;
let suppressNavClick = false;

function clampNavScroll(value) {
  const max = Math.max(0, navViewport.scrollWidth - navViewport.clientWidth);
  return Math.min(max, Math.max(0, value));
}

function animateNavScroll() {
  const distance = navTargetScroll - navViewport.scrollLeft;
  if (Math.abs(distance) < 1) {
    navViewport.scrollLeft = navTargetScroll;
    navAnimationFrame = 0;
    syncNavEdges();
    return;
  }

  navViewport.scrollLeft += distance * .24;
  syncNavEdges();
  navAnimationFrame = requestAnimationFrame(animateNavScroll);
}

function queueNavScroll(target) {
  navTargetScroll = clampNavScroll(target);
  if (!navAnimationFrame) navAnimationFrame = requestAnimationFrame(animateNavScroll);
}

function syncNavEdges() {
  const max = Math.max(0, navViewport.scrollWidth - navViewport.clientWidth);
  const position = navViewport.scrollLeft;
  navShell.dataset.scrollable = String(max > 1);
  navShell.dataset.atStart = String(position <= 2);
  navShell.dataset.atEnd = String(position >= max - 2);
}

navViewport.addEventListener('scroll', syncNavEdges, { passive: true });
window.addEventListener('resize', syncNavEdges, { passive: true });
syncNavEdges();

navViewport.addEventListener('pointerdown', (event) => {
  if (event.button !== 0) return;
  cancelAnimationFrame(navAnimationFrame);
  navAnimationFrame = 0;
  suppressNavClick = false;
  navDrag = {
    pointerId: event.pointerId,
    startX: event.clientX,
    startScrollLeft: navTargetScroll,
    moved: false
  };
});
navViewport.addEventListener('pointermove', (event) => {
  if (!navDrag || navDrag.pointerId !== event.pointerId) return;
  const distance = event.clientX - navDrag.startX;
  if (!navDrag.moved && Math.abs(distance) <= 4) return;
  navDrag.moved = true;
  navViewport.setPointerCapture(event.pointerId);
  navViewport.classList.add('is-dragging');
  queueNavScroll(navDrag.startScrollLeft - distance);
});
function endNavDrag(event) {
  if (!navDrag || navDrag.pointerId !== event.pointerId) return;
  suppressNavClick = navDrag.moved;
  if (navViewport.hasPointerCapture(event.pointerId)) navViewport.releasePointerCapture(event.pointerId);
  navViewport.classList.remove('is-dragging');
  navDrag = null;
}
navViewport.addEventListener('pointerup', endNavDrag);
navViewport.addEventListener('pointercancel', endNavDrag);
navViewport.addEventListener('dragstart', (event) => event.preventDefault());
navViewport.addEventListener('click', (event) => {
  if (!suppressNavClick) return;
  event.preventDefault();
  event.stopPropagation();
  suppressNavClick = false;
});




/* Account dialog */
const authDialog = document.querySelector('#auth-dialog');
let accountReady = requestApi('/api/auth/session').then(applyAccount).catch((error) => {
  console.warn(error.message);
}).finally(() => { accountReady = null; });

/* Assistant settings */
{
  const trigger = document.querySelector('[data-assistant-settings]');
  const dialog = document.querySelector('#assistant-settings');
  const form = dialog.querySelector('[data-settings-form]');
  const status = dialog.querySelector('[data-settings-status]');
  const submit = form.querySelector('button[type="submit"]');
  const fields = form.elements;
  let revision = 0;

  function showStatus(message, tone = '') {
    status.textContent = message;
    status.dataset.tone = tone;
  }

  function toggleModel() {
    const enabled = fields.custom_model.checked;
    form.querySelector('[data-settings-model-fields]').hidden = !enabled;
    for (const name of ['model', 'base_url', 'api_key']) fields[name].disabled = !enabled;
    fields.model.required = enabled;
    form.querySelector('[data-settings-model-default]').hidden = enabled;
  }

  function showSettings(settings) {
    form.reset();
    fields.custom_model.checked = Boolean(settings.model);
    fields.model.value = settings.model;
    fields.base_url.value = settings.base_url;
    fields.api_key.placeholder = settings.has_api_key ? '已保存，留空保留' : '';
    fields.tavily_key.placeholder = settings.has_tavily_key ? '已保存，留空保留' : '';
    fields.tavily_key.disabled = false;
    form.querySelector('[data-settings-clear-search]').hidden = !settings.has_tavily_key;
    form.querySelector('[data-settings-model-default]').textContent =
      settings.default_model === 'free_pool' ? '当前默认使用免费模型池。' : '当前默认使用站点配置的模型。';
    form.querySelector('#settings-search-hint').textContent =
      settings.default_search ? '未填写时使用站点的搜索配置。' : '填写密钥后可用 Tavily 搜索网页。';
    toggleModel();
    form.hidden = false;
  }

  fields.custom_model.addEventListener('change', toggleModel);
  fields.clear_tavily.addEventListener('change', () => {
    fields.tavily_key.disabled = fields.clear_tavily.checked;
  });
  fields.tavily_key.addEventListener('input', () => {
    if (fields.tavily_key.value) fields.clear_tavily.checked = false;
  });
  dialog.querySelector('[data-settings-close]').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => {
    revision += 1;
    form.reset();
    trigger.focus();
  });

  trigger.addEventListener('click', async () => {
    await accountReady;
    if (dialog.open) return;
    if (!account) {
      document.querySelector('.account-link[href="#sign-in"]').click();
      return;
    }
    const current = ++revision;
    submit.disabled = false;
    form.hidden = true;
    showStatus('正在读取设置…');
    dialog.showModal();
    try {
      const settings = await requestApi('/api/assistant/settings');
      if (!dialog.open || current !== revision) return;
      showSettings(settings);
      showStatus('');
    } catch (error) {
      if (dialog.open && current === revision) showStatus(error.message, 'error');
    }
  });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    const current = revision;
    const body = { model: fields.custom_model.checked ? fields.model.value.trim() : '' };
    if (fields.custom_model.checked && !body.model) {
      showStatus('请输入模型名称。', 'error');
      fields.model.focus();
      return;
    }
    if (body.model) {
      body.base_url = fields.base_url.value.trim() || null;
      if (fields.api_key.value.trim()) body.api_key = fields.api_key.value.trim();
    }
    if (fields.clear_tavily.checked) body.tavily_key = '';
    else if (fields.tavily_key.value.trim()) body.tavily_key = fields.tavily_key.value.trim();
    submit.disabled = true;
    showStatus('正在保存…');
    try {
      const settings = await requestApi('/api/assistant/settings', { method: 'PUT', body });
      if (!dialog.open || current !== revision) return;
      showSettings(settings);
      loadChatModels(account);
      showStatus('设置已保存。', 'success');
    } catch (error) {
      if (dialog.open && current === revision) {
        showStatus(error.validationErrors?.[0]?.msg || error.message, 'error');
      }
    } finally {
      if (current === revision) submit.disabled = false;
    }
  });
}

if (authDialog) {
  const authForm = authDialog.querySelector('[data-auth-form]');
  const authTriggers = [...document.querySelectorAll('.account-link[href="#sign-in"], .account-link[href="#sign-up"]')];
  const authTitle = authDialog.querySelector('#auth-title');
  const authSummary = authDialog.querySelector('[data-auth-summary]');
  const authSubmitLabel = authDialog.querySelector('[data-auth-submit-label]');
  const authStatus = authDialog.querySelector('[data-auth-status]');
  const authEmailField = authDialog.querySelector('[data-auth-email-field]');
  const authCodeField = authDialog.querySelector('[data-auth-code-field]');
  const authSendCode = authDialog.querySelector('[data-auth-send-code]');
  const authSubmit = authDialog.querySelector('[data-auth-submit]');
  const authLogout = document.querySelector('[data-auth-logout]');
  const authConfirmField = authDialog.querySelector('[data-auth-confirm-field]');
  const authName = authDialog.querySelector('#auth-name');
  const authEmail = authDialog.querySelector('#auth-email');
  const authCode = authDialog.querySelector('#auth-code');
  const authPassword = authDialog.querySelector('#auth-password');
  const authConfirm = authDialog.querySelector('#auth-confirm-password');
  const authSwitch = authDialog.querySelector('[data-auth-switch]');
  const authSwitchButton = authDialog.querySelector('[data-auth-switch-mode]');
  let authMode = 'sign-in';
  let authReturnFocus = null;

  const authCopy = {
    'sign-in': {
      title: 'Welcome back',
      summary: 'Load your profile.',
      submit: 'LOGIN',
      switch: 'New here?',
      switchLabel: 'Create an account',
      switchMode: 'sign-up'
    },
    'sign-up': {
      title: 'Create your account',
      summary: 'Verify your email to create an account.',
      submit: 'SIGN UP',
      switch: 'Already have an account?',
      switchLabel: 'Sign in instead',
      switchMode: 'sign-in'
    }
  };

  function setAuthStatus(message = '', tone = 'error') {
    authStatus.textContent = message;
    authStatus.hidden = !message;
    if (message) authStatus.dataset.tone = tone;
    else authStatus.removeAttribute('data-tone');
  }

  function setFieldError(input, message = '') {
    const field = input.closest('.auth-field');
    const error = field?.querySelector(`[data-auth-error-for="${input.name}"]`);
    if (message) input.setAttribute('aria-invalid', 'true');
    else input.removeAttribute('aria-invalid');
    if (error) {
      error.textContent = message;
      error.hidden = !message;
    }
  }

  function showAuthRequestError(error) {
    const fields = { username: authName, email: authEmail, password: authPassword, code: authCode };
    let firstInvalid;
    for (const { loc, msg } of error.validationErrors ?? []) {
      const input = loc?.[0] === 'body' && Object.hasOwn(fields, loc[1]) ? fields[loc[1]] : null;
      if (!input || !msg) continue;
      setFieldError(input, msg.replace(/^Value error, /, ''));
      firstInvalid ??= input;
    }
    setAuthStatus(firstInvalid ? 'Check the highlighted fields and try again.' : error.message);
    firstInvalid?.focus();
  }

  function clearAuthErrors() {
    authForm.querySelectorAll('[aria-invalid="true"]').forEach((input) => input.removeAttribute('aria-invalid'));
    authForm.querySelectorAll('[data-auth-error-for]').forEach((error) => {
      error.textContent = '';
      error.hidden = true;
    });
    setAuthStatus();
  }

  function setAuthMode(mode) {
    if (!authCopy[mode] || authSubmit.disabled || authSendCode.disabled) return;
    authMode = mode;
    const copy = authCopy[mode];
    const isSignUp = mode === 'sign-up';

    authTitle.textContent = copy.title;
    authSummary.textContent = copy.summary;
    authSubmitLabel.textContent = copy.submit;
    authEmailField.hidden = !isSignUp;
    authCodeField.hidden = !isSignUp;
    authConfirmField.hidden = !isSignUp;
    authConfirm.required = isSignUp;
    authPassword.autocomplete = isSignUp ? 'new-password' : 'current-password';
    authConfirm.autocomplete = 'new-password';
    authSwitch.firstChild.textContent = `${copy.switch} `;
    authSwitchButton.textContent = copy.switchLabel;
    authSwitchButton.dataset.authSwitchMode = copy.switchMode;
    clearAuthErrors();

    return true;
  }

  function openAuthDialog(mode, trigger) {
    if (!setAuthMode(mode)) return;
    authReturnFocus = trigger;
    if (projectPanel.open) closeProjectPanel(false);
    if (!authDialog.open) authDialog.showModal();
    for (const entry of authTriggers) entry.setAttribute('aria-expanded', 'false');
    trigger?.setAttribute('aria-expanded', 'true');
    authName.focus();
  }

  function closeAuthDialog() {
    if (authDialog.open) authDialog.close();
  }

  function validateAuthForm() {
    clearAuthErrors();
    const issues = [];
    const isSignUp = authMode === 'sign-up';
    const email = authEmail.value.trim();
    const password = authPassword.value;
    const name = authName.value.trim();
    const confirmation = authConfirm.value;
    const passwordLength = [...password].length;

    if (!/^[\p{L}\p{N}_.-]{3,32}$/u.test(name)) {
      issues.push({ input: authName, message: 'Use 3–32 letters, numbers, underscores, dots, or hyphens.' });
    }
    if (isSignUp && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      issues.push({ input: authEmail, message: 'Enter a valid email address.' });
    }
    if (isSignUp && !/^\d{6}$/.test(authCode.value.trim())) {
      issues.push({ input: authCode, message: 'Enter the six-digit verification code.' });
    }
    if (!password) {
      issues.push({ input: authPassword, message: 'Enter your password.' });
    } else if (passwordLength < 8 || passwordLength > 128) {
      issues.push({ input: authPassword, message: 'Use 8–128 characters.' });
    }
    if (isSignUp && !confirmation) {
      issues.push({ input: authConfirm, message: 'Confirm your password.' });
    } else if (isSignUp && confirmation !== password) {
      issues.push({ input: authConfirm, message: 'Passwords do not match.' });
    }

    if (issues.length) {
      for (const issue of issues) setFieldError(issue.input, issue.message);
      setAuthStatus(`Check ${issues.length === 1 ? 'the highlighted field' : 'the highlighted fields'} and try again.`);
      issues[0].input.focus();
      return false;
    }

    return true;
  }

  for (const trigger of authTriggers) {
    const mode = trigger.getAttribute('href') === '#sign-up' ? 'sign-up' : 'sign-in';
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.setAttribute('aria-controls', 'auth-dialog');
    trigger.setAttribute('aria-expanded', 'false');
    trigger.addEventListener('click', (event) => {
      event.preventDefault();
      openAuthDialog(mode, trigger);
    });
  }

  authSwitchButton.addEventListener('click', () => {
    if (setAuthMode(authSwitchButton.dataset.authSwitchMode)) authName.focus();
  });

  authDialog.querySelector('[data-auth-close]').addEventListener('click', closeAuthDialog);
  authDialog.addEventListener('close', () => {
    for (const entry of authTriggers) entry.setAttribute('aria-expanded', 'false');
    clearAuthErrors();
    authPassword.value = '';
    authConfirm.value = '';
    authCode.value = '';
    if (account) {
      if (!helperForm.hidden) helperInput.focus();
      else authLogout.focus();
    } else if (authReturnFocus) {
      authReturnFocus.focus();
    }
  });

  authForm.addEventListener('input', (event) => {
    if (event.target.matches('input')) {
      setFieldError(event.target);
      setAuthStatus();
    }
  });
  authSendCode.addEventListener('click', async () => {
    if (authSendCode.disabled || authSubmit.disabled) return;
    const email = authEmail.value.trim();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      setFieldError(authEmail, 'Enter a valid email address.');
      authEmail.focus();
      return;
    }
    authSendCode.disabled = true;
    try {
      const res = await requestApi('/api/auth/register/code', { method: 'POST', body: { email } });
      setAuthStatus(res.message, 'success');
    } catch (error) {
      showAuthRequestError(error);
    } finally {
      authSendCode.disabled = false;
    }
  });

  authForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (authSubmit.disabled || authSendCode.disabled || !validateAuthForm()) return;
    const isSignUp = authMode === 'sign-up';
    const body = { username: authName.value.trim(), password: authPassword.value };
    if (isSignUp) Object.assign(body, { email: authEmail.value.trim(), code: authCode.value.trim() });
    authSubmit.disabled = true;
    try {
      if (accountReady) await accountReady;
      const path = isSignUp ? '/api/auth/register' : '/api/auth/login';
      applyAccount(await requestApi(path, { method: 'POST', body }));
      closeAuthDialog();
    } catch (error) {
      showAuthRequestError(error);
    } finally {
      authSubmit.disabled = false;
    }
  });

  authLogout.addEventListener('click', async () => {
    authLogout.disabled = true;
    try {
      applyAccount(await requestApi('/api/auth/logout', { method: 'POST' }));
      authTriggers[0].focus();
    } catch (error) {
      openAuthDialog('sign-in', authLogout);
      setAuthStatus(error.message);
    } finally {
      authLogout.disabled = false;
    }
  });

  if (location.hash === '#sign-in' || location.hash === '#sign-up') {
    const mode = location.hash === '#sign-up' ? 'sign-up' : 'sign-in';
    openAuthDialog(mode, authTriggers.find((entry) => entry.getAttribute('href') === location.hash));
    history.replaceState(null, '', '#home');
  }
}

