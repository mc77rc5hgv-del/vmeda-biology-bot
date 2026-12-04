const root = "/api/v1/web-store";
const element = (id) => document.getElementById(id);
const message = element("message");
const money = new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB", maximumFractionDigits: 0 });
const date = new Intl.DateTimeFormat("ru-RU", { dateStyle: "short", timeStyle: "short" });
const statuses = {
  creating: "Создаётся", pending: "Ожидает оплаты", paid: "Оплачено",
  failed: "Оплата не прошла", cancelled: "Отменён или истёк",
  creation_rejected: "Счёт не создан", creation_unknown: "Требуется сверка", creation_closed: "Закрыт",
};
let offset = 0;
let draft;

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const response = await fetch(root + path, { ...options, cache: "no-store" });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const error = new Error(typeof data.detail === "string" ? data.detail : "Запрос не выполнен. Проверь данные.");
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

function node(tag, value) {
  const item = document.createElement(tag);
  if (value) item.textContent = value;
  return item;
}

async function copy(url) {
  await navigator.clipboard.writeText(url);
  message.textContent = "Ссылка скопирована.";
}

function orderRow(order) {
  const row = node("div");
  row.className = "order";
  const label = node("div");
  const name = order.reference || "Счёт " + order.id.slice(-8);
  label.append(node("strong", name), node("p", [
    statuses[order.status] || "Проверяется", money.format(order.amount_minor / 100), date.format(order.created * 1000),
  ].join(" · ")));
  row.append(label);
  if (order.url) {
    const button = node("button", "Копировать ссылку");
    button.className = "secondary";
    button.type = "button";
    button.addEventListener("click", () => action(button, () => copy(order.url)));
    row.append(button);
  }
  return row;
}

async function refresh(nextOffset = offset) {
  let data;
  try {
    data = await api("/admin/orders?offset=" + nextOffset);
  } catch (error) {
    if (![401, 403].includes(error.status)) throw error;
    element("admin").hidden = true;
    element("login").hidden = false;
    if (error.status === 403) throw error;
    return;
  }
  offset = nextOffset;
  element("login").hidden = true;
  element("admin").hidden = false;
  element("invoice-form").querySelector("button").hidden = !data.available;
  if (!data.available) message.textContent = "СБП временно недоступна.";
  element("orders").replaceChildren(...(data.orders.length ? data.orders.map(orderRow) : [node("p", "Счетов пока нет.")]));
  element("previous").hidden = offset === 0;
  element("next").hidden = !data.has_more;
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
    await refresh(0);
  });
});
element("invoice-form").addEventListener("submit", (event) => {
  event.preventDefault();
  action(event.currentTarget.querySelector("button"), async () => {
    const amount = element("amount").valueAsNumber;
    const reference = element("reference").value.trim();
    if (!draft || draft.amount !== amount || draft.reference !== reference) {
      draft = { amount, reference, request_key: crypto.randomUUID().replaceAll("-", "") };
    }
    const bill = await api("/admin/orders", draft);
    draft = undefined;
    element("payment-url").value = bill.url || "";
    element("latest").hidden = !bill.url;
    if (bill.url) element("copy").focus();
    await refresh(0);
    message.textContent = bill.url ? "Счёт создан. Отправь покупателю ссылку." : "Счёт сохранён. Проверь его статус в истории.";
  });
});
element("copy").addEventListener("click", (event) => action(event.currentTarget, () => copy(element("payment-url").value)));
element("refresh").addEventListener("click", (event) => action(event.currentTarget, () => refresh()));
element("previous").addEventListener("click", (event) => action(event.currentTarget, () => refresh(offset - 30)));
element("next").addEventListener("click", (event) => action(event.currentTarget, () => refresh(offset + 30)));
element("logout").addEventListener("click", (event) => action(event.currentTarget, async () => {
  await api("/logout", {});
  draft = undefined;
  element("invoice-form").reset();
  element("orders").replaceChildren();
  element("latest").hidden = true;
  element("payment-url").value = "";
  await refresh(0);
  element("start").focus();
}));
refresh().catch((error) => { message.textContent = error.message; });
