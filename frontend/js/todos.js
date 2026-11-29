const planPanel = document.querySelector('#plan');
const todoForm = planPanel.querySelector('[data-todo-form]');
const todoLists = planPanel.querySelector('[data-todo-lists]');
const todoStatus = planPanel.querySelector('[data-todo-status]');
const todoLogin = planPanel.querySelector('[data-todo-login]');
const todoContent = planPanel.querySelector('[data-todo-content]');
const todoCancel = planPanel.querySelector('[data-todo-cancel]');
const todoSubmit = todoForm.querySelector('[type="submit"]');
const todoTimes = todoForm.querySelector('[data-todo-times]');
const todoDate = planPanel.querySelector('[data-todo-date]');
const todoIcons = {
  add: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 4v12M4 10h12"></path></svg>',
  save: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="m4 10.5 4 4 8-9"></path></svg>',
  more: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5 10h.01m4.99 0h.01m4.99 0h.01"></path></svg>',
  编辑: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="m4 16 .7-3.3 8.6-8.6a1.5 1.5 0 0 1 2.1 2.1l-8.6 8.6z"></path></svg>',
  删除: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 6h12M8 6V4h4v2M6 6l.7 10h6.6L14 6"></path></svg>'
};
const todoFields = ['title', 'date', 'start', 'end', 'deadline'];
let editingTodo = null;
let todoRequest = 0;
let todoBusy = false;

function resetTodoForm() {
  editingTodo = null;
  todoForm.elements.deadline.type = 'datetime-local';
  todoForm.reset();
  todoTimes.open = false;
  todoSubmit.innerHTML = todoIcons.add;
  todoSubmit.setAttribute('aria-label', '添加待办');
  todoCancel.hidden = true;
}

function editTodo(todo) {
  editingTodo = todo;
  todoForm.elements.deadline.type = todo.deadline?.length === 10 ? 'date' : 'datetime-local';
  for (const name of todoFields) {
    const value = todo[name] || '';
    todoForm.elements[name].value = name === 'title' ? value : value.slice(0, 16);
  }
  todoTimes.open = ['date', 'start', 'end', 'deadline'].some((name) => todo[name]);
  todoSubmit.innerHTML = todoIcons.save;
  todoSubmit.setAttribute('aria-label', '保存待办');
  todoCancel.hidden = false;
  todoForm.elements.title.focus();
}

function formatTodoSchedule(todo, slice = 0) {
  // Shared schedule formatting for the plan list and chat confirmation card.
  const shorten = (value) => (slice ? value.slice(0, slice) : value);
  const wrap = (label, value) => (value ? label + " " + shorten(value).replace("T", " ") : null);
  return [
    todo.date && "日期 " + todo.date,
    wrap("开始", todo.start),
    wrap("结束", todo.end),
    wrap("截止", todo.deadline),
  ].filter(Boolean);
}

function renderTodoRow(todo) {
  const row = document.createElement('div');
  row.className = 'todo-row';
  row.classList.toggle('todo-done', todo.done);
  const face = document.createElement('div');
  face.className = 'todo-face swipe-face';
  const done = document.createElement('input');
  done.type = 'checkbox';
  done.checked = todo.done;
  done.setAttribute('aria-label', `完成 ${todo.title}`);
  done.addEventListener('change', async () => {
    const saved = await changeTodo(`/api/todos/${todo.id}`, 'PATCH', { done: done.checked });
    if (!saved) done.checked = todo.done;
  });

  const copy = document.createElement('div');
  copy.className = 'todo-copy';
  const title = document.createElement('h3');
  title.textContent = todo.title;
  const time = document.createElement('small');
  const times = formatTodoSchedule(todo, 16);
  copy.append(title);
  if (times.length || todo.date) {
    time.textContent = times.join(' · ') || '全天';
    copy.append(time);
  }

  const tag = document.createElement('span');
  tag.className = 'todo-tag';
  tag.textContent = todo.done ? '已完成' : '待完成';
  const toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.className = 'todo-action todo-more';
  toggle.innerHTML = todoIcons.more;
  toggle.setAttribute('aria-label', `${todo.title}的操作`);
  face.append(done, copy, tag, toggle);

  const actions = document.createElement('div');
  actions.className = 'todo-actions';
  actions.id = `todo-actions-${todo.id}`;
  toggle.setAttribute('aria-controls', actions.id);
  for (const [text, action] of [
    ['编辑', () => {
      toggle.click();
      editTodo(todo);
    }],
    ['删除', async () => {
      if (!window.confirm('删除这条待办？')) return;
      if (await changeTodo(`/api/todos/${todo.id}`, 'DELETE') && editingTodo?.id === todo.id) resetTodoForm();
    }]
  ]) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'todo-action';
    button.innerHTML = todoIcons[text];
    button.append(text);
    button.setAttribute('aria-label', `${text} ${todo.title}`);
    actions.append(button);
    button.addEventListener('click', action);
  }
  row.append(face, actions);
  bindSwipeRow(row, face, done, toggle, actions, () => todoBusy);
  return row;
}

function renderTodoGroup(label, todos) {
  const section = document.createElement('section');
  section.className = 'todo-group';
  const title = document.createElement('h2');
  title.textContent = label;
  const count = document.createElement('span');
  count.textContent = todos.length;
  title.append(count);
  section.append(title);
  if (!todos.length) {
    const empty = document.createElement('p');
    empty.textContent = '暂无待办';
    section.append(empty);
  }
  for (const todo of todos) section.append(renderTodoRow(todo));
  return section;
}

function renderTodos(data) {
  todoDate.textContent = data.date;
  const groups = [renderTodoGroup('今日', data.todos)];
  if (data.unscheduled?.length) groups.push(renderTodoGroup('未排期', data.unscheduled));
  todoLists.replaceChildren(...groups);
}

async function loadTodos() {
  const request = ++todoRequest;
  todoLogin.hidden = Boolean(account) || Boolean(accountReady);
  todoContent.hidden = !account;
  todoStatus.textContent = '';
  if (planPanel.hidden || !account) return;
  if (!todoLists.firstElementChild) todoStatus.textContent = '正在读取待办…';
  try {
    const data = await requestApi('/api/todos/today');
    if (request !== todoRequest) return;
    renderTodos(data);
    todoStatus.textContent = '';
  } catch (error) {
    if (request !== todoRequest) return;
    if (error.status === 401) applyAccount({ authenticated: false });
    else todoStatus.textContent = error.message;
  }
}

async function changeTodo(path, method, body) {
  if (todoBusy) return false;
  const currentAccount = account;
  todoBusy = true;
  const controls = [...todoContent.querySelectorAll('button, input')];
  controls.forEach((control) => { control.disabled = true; });
  try {
    await requestApi(path, { method, body });
    if (currentAccount !== account) return false;
    await loadTodos();
    return currentAccount === account;
  } catch (error) {
    if (currentAccount !== account) return false;
    if (error.status === 401) applyAccount({ authenticated: false });
    else todoStatus.textContent = error.message;
    return false;
  } finally {
    controls.forEach((control) => { control.disabled = false; });
    todoBusy = false;
  }
}

todoForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  const body = Object.fromEntries(todoFields.map((name) => [name, todoForm.elements[name].value.trim() || null]));
  if (!body.title) {
    todoStatus.textContent = '请输入待办事项。';
    return;
  }
  const id = editingTodo?.id;
  if (!id && !body.date && !body.start) {
    body.date = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', dateStyle: 'short' }).format();
  }
  if (await changeTodo(id ? `/api/todos/${id}` : '/api/todos', id ? 'PATCH' : 'POST', body)) resetTodoForm();
});
todoCancel.addEventListener('click', resetTodoForm);
todoLogin.addEventListener('click', () => document.querySelector('.account-link[href="#sign-in"]').click());
document.addEventListener('viewchange', loadTodos);
document.addEventListener('accountchange', () => {
  resetTodoForm();
  todoDate.textContent = '';
  todoLists.replaceChildren();
  loadTodos();
});
if (accountReady) accountReady.then(() => { todoLogin.hidden = Boolean(account); });
else loadTodos();
