const root = "/api/v1/web-store";
const element = (id) => document.getElementById(id);
const money = new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB", maximumFractionDigits: 2, minimumFractionDigits: 0 });
const date = new Intl.DateTimeFormat("ru-RU", { dateStyle: "long" });
const message = element("message");
let catalog;
const requestKeys = new Map();

function node(tag, value, className) {
  const item = document.createElement(tag);
  if (value) item.textContent = value;
  if (className) item.className = className;
  return item;
}

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const response = await fetch(root + path, { ...options, cache: "no-store" });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const error = new Error(typeof data.detail === "string" ? data.detail : "Сервис недоступен. Попробуй позже.");
    error.status = response.status;
    throw error;
  }
  return response.json();
}

async function action(button, callback) {
  button.disabled = true;
  message.textContent = "";
  try {
    await callback();
  } catch (error) {
    message.textContent = error.message || "Не удалось выполнить запрос.";
  } finally {
    button.disabled = false;
  }
}

function requestKey(plan, subject) {
  const slot = JSON.stringify([plan, subject]);
  if (!requestKeys.has(slot)) requestKeys.set(slot, crypto.randomUUID().replaceAll("-", ""));
  return [slot, requestKeys.get(slot)];
}

function paymentLink(url) {
  const link = node("a", "Перейти к оплате", "button");
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

function renderPlan(plan) {
  const card = node("article", "", plan.featured ? "panel plan featured" : "panel plan");
  card.append(node("h3", plan.title), node("p", money.format(plan.price_rub), "price"));
  if (plan.benefits.length) {
    const list = node("ul");
    for (const benefit of plan.benefits) list.append(node("li", benefit));
    card.append(list);
  }
  const selector = node("select");
  if (plan.subject_options.length) {
    selector.id = "subject-" + plan.id;
    const label = node("label", "Предмет");
    label.htmlFor = selector.id;
    selector.append(new Option("Выбери предмет", ""));
    for (const choice of plan.subject_options) {
      const option = new Option(choice.title, choice.id);
      option.disabled = Boolean(choice.unavailable_reason);
      selector.append(option);
    }
    card.append(label, selector);
  }
  const button = node("button", "Создать счёт СБП");
  button.type = "button";
  const setDisabled = () => {
    button.disabled = !catalog.available || Boolean(plan.unavailable_reason) ||
      (plan.subject_options.length > 0 && !selector.value);
  };
  selector.addEventListener("change", setDisabled);
  button.addEventListener("click", async () => {
    const subject = selector.value || null;
    const [slot, key] = requestKey(plan.id, subject);
    await action(button, async () => {
      selector.disabled = true;
      try {
        const order = await api("/checkout", {
          tier_id: plan.id, subject, request_key: key, expected_price: plan.price_rub,
        });
        if (order.url) {
          const link = paymentLink(order.url);
          button.replaceWith(link);
          link.focus();
        }
        message.textContent = "Счёт создан. После оплаты обнови историю.";
        await refreshOrders();
      } catch (error) {
        if (error.status === 409) requestKeys.delete(slot);
        throw error;
      } finally {
        selector.disabled = false;
      }
    });
    setDisabled();
  });
  card.append(button);
  if (plan.unavailable_reason) card.append(node("p", plan.unavailable_reason, "note"));
  setDisabled();
  return card;
}

const statuses = {
  creating: "Создаётся",
  pending: "Ожидает оплаты",
  applied: "Оплачено, доступ выдан",
  review: "На проверке",
  resolved_keep: "Проверка завершена",
  failed: "Ошибка оплаты",
  cancelled: "Отменён",
  creation_rejected: "Счёт не создан",
  creation_unknown: "Требуется проверка",
  confirmed: "Подтверждён, выдаётся доступ",
};

async function refreshOrders() {
  const data = await api("/orders");
  const rows = data.orders.map((order) => {
    const plan = catalog.plans.find((item) => item.id === order.tier_id);
    const row = node("div", "", "order");
    const label = node("div");
    label.append(node("strong", plan?.title || "Подписка VMEDA"),
      node("p", [statuses[order.status] || "Проверяется", money.format(order.amount_minor / 100),
        date.format(order.created * 1000)].join(" · "), "note"));
    row.append(label);
    if (order.url) row.append(paymentLink(order.url));
    return row;
  });
  element("orders").replaceChildren(...(rows.length ? rows : [node("p", "Счетов пока нет.", "note")]));
}

async function refreshStore() {
  try {
    catalog = await api("/catalog");
  } catch (error) {
    element("store").hidden = true;
    element("login").hidden = false;
    if (error.status !== 401) throw error;
    return;
  }
  element("login").hidden = true;
  element("store").hidden = false;
  element("account").textContent = "Telegram ID " + catalog.account_id;
  const current = catalog.current;
  element("current").textContent = current.active ?
    [current.title, current.expires_at ? "до " + date.format(new Date(current.expires_at)) : ""].filter(Boolean).join(" · ") :
    "Активной подписки нет";
  element("plans").replaceChildren(...catalog.plans.map(renderPlan));
  if (!catalog.available) message.textContent = "СБП временно недоступна.";
  await refreshOrders();
}

element("start").addEventListener("click", (event) => action(event.currentTarget, async () => {
  const result = await api("/login/start", {});
  element("open-bot").href = result.url;
  element("code").value = "";
  element("code-form").hidden = false;
  element("open-bot").focus();
}));
element("code-form").addEventListener("submit", (event) => {
  event.preventDefault();
  action(event.currentTarget.querySelector("button"), async () => {
    await api("/login/finish", { code: element("code").value });
    element("code").value = "";
    element("code-form").hidden = true;
    await refreshStore();
  });
});
element("logout").addEventListener("click", (event) => action(event.currentTarget, async () => {
  await api("/logout", {});
  requestKeys.clear();
  element("plans").replaceChildren();
  element("orders").replaceChildren();
  await refreshStore();
  element("start").focus();
}));
element("refresh").addEventListener("click", (event) => action(event.currentTarget, refreshStore));
refreshStore().catch((error) => { message.textContent = error.message; });
