import { paidSubjectTitles, subscriptionReturnPath, planSubject } from "../lib/subscriptions";
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import { ArrowLeft, Check, ShieldCheck, Sparkles } from "lucide-react";
import { fetchSubscriptionCatalog, createSubscriptionInvoice, createSbpSubscription, fetchSubscriptionPayment, fetchBillingHistory, type SubscriptionPlan } from "../lib/apiClient";
import { useAuthStore, useUiStore } from "../lib/store";
import { canOpenInvoice, openInvoice, openPaymentLink, openTelegramLink, useTelegramBackButton } from "../lib/telegram";
import { StateMessage } from "../components/StateMessage";
import { Skeleton } from "../components/Skeleton";
import styles from "./Subscriptions.module.css";
const date = (value: string) => new Date(value).toLocaleDateString("ru-RU", {day: "numeric", month: "long", year: "numeric"});
const term = (plan: SubscriptionPlan) => plan.duration_days ? `${plan.duration_days} дней` : plan.expires_at ? `до ${date(plan.expires_at)}` : "Без срока окончания";

function offersSubject(plan: SubscriptionPlan, subjectId: string): boolean {
  if (!subjectId || !plan.subjects) return true;
  if (subjectId === "anatomy_tests") return plan.anatomy_tests ?? plan.subjects.includes("anatomy");
  return plan.subjects.includes(subjectId);
}

export function SubscriptionsPage() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const requested = params.get("subject") ?? "";
  const subjectId = Object.hasOwn(paidSubjectTitles, requested) ? requested : "";
  const returnTo = subscriptionReturnPath(params.get("returnTo"));
  useTelegramBackButton(() => navigate(returnTo));
  const userId = useAuthStore(state => state.profile?.userId);
  const authenticated = useAuthStore(state => state.status === "authenticated");
  const selectedCourse = useUiStore(state => state.selectedCourse);
  const [course, setCourse] = useState<number>(subjectId ? 0 : selectedCourse);
  const [choices, setChoices] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const storageKey = `vmeda:pending-subscription:${userId}`;
  const [pending, setPending] = useState<string | null>(() => { try { return localStorage.getItem(storageKey); } catch { return null; } });
  const [pendingUrl, setPendingUrl] = useState<string | null>(() => { try { return localStorage.getItem(storageKey + ":url"); } catch { return null; } });
  const mounted = useRef(true);
  const lock = useRef(false);
  const sbpRequests = useRef(new Map<string, string>());
  const client = useQueryClient();
  const catalog = useQuery({
    queryKey: ["subscriptions", "catalog", userId],
    queryFn: fetchSubscriptionCatalog,
    enabled: authenticated,
    refetchInterval: 15_000,
    refetchOnWindowFocus: "always",
  });
  const history = useQuery({queryKey: ["subscriptions", "history", userId], queryFn: fetchBillingHistory, enabled: authenticated, refetchInterval: pending ? 15000 : false});
  const receipt = useQuery({queryKey: ["subscriptions", "payment", userId, pending], queryFn: () => fetchSubscriptionPayment(pending!), enabled: authenticated && Boolean(pending), refetchInterval: query => query.state.data?.status === "processing" || !query.state.data ? (pending?.startsWith("sbp_") ? 5000 : 2000) : false, retry: 2});
  useEffect(() => {
    mounted.current = true;
    queueMicrotask(() => { if (mounted.current) { try { setPending(localStorage.getItem(storageKey)); setPendingUrl(localStorage.getItem(storageKey + ":url")); } catch { /* Current session still works. */ } } });
    return () => { mounted.current = false; };
  }, [storageKey]);
  const remember = (id: string | null, url?: string) => {
    try {
      if (id) localStorage.setItem(storageKey, id); else localStorage.removeItem(storageKey);
      if (id && !id.startsWith("sbp_") && url) localStorage.setItem(storageKey + ":url", url);
      else localStorage.removeItem(storageKey + ":url");
    } catch { /* Poll in this session. */ }
    if (mounted.current) { setPending(id); setPendingUrl(url ?? null); }
  };
  useEffect(() => {
    if (receipt.data?.status === "applied") {
      try { localStorage.removeItem(storageKey); localStorage.removeItem(storageKey + ":url"); } catch { /* No pending payment. */ }
      queueMicrotask(() => { if (mounted.current) { setPending(null); setPendingUrl(null); setNotice("Подписка активирована! Доступ обновлён в боте и miniapp."); } });
      for (const key of ["subscription", "subscriptions", "access", "me", "subjects", "subject", "section", "group", "material", "learning", "dashboard"]) void client.invalidateQueries({queryKey: [key]});
    }
  }, [receipt.data?.status, client, storageKey]);
  useEffect(() => {
    const status = receipt.data?.status;
    if (status === "failed" || status === "cancelled" || status === "resolved_keep") {
      const message = status === "resolved_keep" ? "Проверка платежа завершена. Твой действующий доступ сохранён." : "Счёт отменён или не оплачен. Можно выбрать тариф снова.";
      queueMicrotask(() => { if (mounted.current) { setNotice(message); setPending(null); setPendingUrl(null); } });
      try { localStorage.removeItem(storageKey); localStorage.removeItem(storageKey + ":url"); } catch { /* Session state is cleared. */ }
      void client.invalidateQueries({queryKey: ["subscriptions", "history", userId]});
    }
  }, [receipt.data?.status, storageKey, client, userId]);
  const chosenSubject = (plan: SubscriptionPlan) => planSubject(plan.subject_options, choices[plan.id], subjectId);
  const buy = async (plan: SubscriptionPlan) => {
    if (lock.current || pending) return;
    lock.current = true; setBusy(true); setNotice("");
    try {
      const invoice = await createSubscriptionInvoice(plan.id, chosenSubject(plan));
      remember(invoice.payment_id, invoice.url);
      openInvoice(invoice.url, status => {
        lock.current = false; if (mounted.current) setBusy(false);
        if (status === "cancelled" || status === "failed") { remember(null); if (mounted.current) setNotice(status === "cancelled" ? "Оплата отменена. Можно выбрать тариф снова." : "Telegram не подтвердил оплату. Попробуй ещё раз."); }
        else { if (mounted.current) setNotice("Проверяем подтверждение платежа. Доступ появится после обработки ботом."); void client.invalidateQueries({queryKey: ["subscriptions", "payment", userId, invoice.payment_id]}); }
      });
    } catch (error) { remember(null); lock.current = false; if (mounted.current) { setBusy(false); setNotice(error instanceof Error ? error.message : "Не удалось открыть оплату"); } }
  };
  const buySbp = async (plan: SubscriptionPlan) => {
    if (lock.current || pending || !userId) return;
    lock.current = true;
    setBusy(true);
    setNotice("");
    try {
      const subject = chosenSubject(plan);
      const slot = JSON.stringify([userId, plan.id, subject, plan.price_rub]);
      const key = sbpRequests.current.get(slot) ?? crypto.randomUUID();
      sbpRequests.current.set(slot, key);
      const invoice = await createSbpSubscription(plan.id, plan.price_rub, key, subject);
      remember(invoice.payment_id, invoice.url ?? undefined);
      sbpRequests.current.delete(slot);
      if (mounted.current) setNotice("Проверяем статус счёта СБП автоматически.");
      void history.refetch();
      if (invoice.url && mounted.current) openPaymentLink(invoice.url);
    } catch (error) {
      if (mounted.current) setNotice(error instanceof Error ? error.message : "Не удалось открыть оплату СБП");
    } finally {
      lock.current = false;
      if (mounted.current) setBusy(false);
    }
  };
  const sbpUrl = pending?.startsWith("sbp_") &&
    (pendingUrl || history.data?.payments.find(item => item.id === pending && item.state === "pending")?.url);
  const resumeSbp = (url: string) => {
    try { openPaymentLink(url); }
    catch (error) { setNotice(error instanceof Error ? error.message : "Не удалось открыть счёт"); }
  };
  const support = () => openTelegramLink(`https://t.me/vmeda_helper?text=${encodeURIComponent("Здравствуйте! Нужна помощь с подпиской VMEDA." + (pending ? ` Платёж: ${pending}` : ""))}`);
  const subjectPlans = catalog.data?.plans.filter(plan => offersSubject(plan, subjectId)) ?? [];
  const directPlan = subjectPlans.find(plan => String(plan.id) === params.get("plan"));
  const visiblePlans = directPlan ? [directPlan] : subjectPlans.filter(plan => !course || plan.courses.includes(course));
  return <div className={`screen ${styles.page}`}>
    <button className={styles.back} onClick={() => navigate(returnTo)}><ArrowLeft size={18} /> {returnTo === "/profile" ? "Профиль" : "К предмету"}</button>
    <header className={styles.heading}><span className={styles.eyebrow}><Sparkles size={16} /> VMEDA</span><h1>{subjectId ? `Доступ: ${paidSubjectTitles[subjectId]}` : "Подписки"}</h1><p>{subjectId ? "Выбери подписку, которая открывает этот предмет. Доступ обновится в боте и miniapp после подтверждения оплаты." : "Выбери доступ для своего курса и готовься в боте и miniapp."}</p></header>
    {!authenticated ? <StateMessage title="Открой miniapp из Telegram" body="Тарифы и оплата доступны после входа через бота." onRetry={() => openTelegramLink("https://t.me/VMEDA_examen_bot")} actionLabel="Открыть бота" /> : catalog.isLoading ? <><Skeleton height={160} radius="22px" /><Skeleton height={250} radius="22px" /></> : catalog.isError || !catalog.data ? <StateMessage title="Не удалось загрузить тарифы" onRetry={() => catalog.refetch()} /> : <>
      <section className={styles.current} aria-label="Текущая подписка"><span className={styles.eyebrow}><ShieldCheck size={18} /> Мой доступ</span><h2>{catalog.data.current.title ?? "Без подписки"}</h2><p>{catalog.data.current.active ? catalog.data.current.expires_at ? `Действует до ${date(catalog.data.current.expires_at)}` : "Без срока окончания" : "Можно выбрать подходящий тариф ниже"}</p><div className={styles.ai}><Sparkles size={18} /><span>AI-запросов осталось: <strong>{catalog.data.current.ai_remaining ?? "без ограничений"}</strong>{catalog.data.current.ai_period === "monthly" ? " в этом месяце" : ""}</span></div>{catalog.data.current.active && <details><summary>Что входит в мою подписку</summary><ul>{catalog.data.current.benefits.map((item, i) => <li key={i}>{item}</li>)}</ul></details>}{catalog.data.current.active && catalog.data.current.access.some(item => item.id === "anatomy_tests" && item.available) && <div className={styles.purchase}><button onClick={() => navigate("/tests/anatomy")}>Открыть мои тесты по анатомии</button></div>}</section>
      {(notice || pending) && <section className={styles.notice} role="status"><p>{receipt.data?.status === "review" ? "Оплата получена. Твоя текущая подписка сохранена. Обратись в поддержку для проверки платежа." : notice || "Проверяем оплату и активацию подписки…"}</p>{pending && <><button onClick={() => receipt.refetch()}>Проверить статус</button>{pendingUrl && !pending.startsWith("sbp_") && !busy && receipt.data?.status !== "review" && <button disabled={!canOpenInvoice()} onClick={() => { try { openInvoice(pendingUrl, status => { if (status === "cancelled" || status === "failed") { remember(null); setNotice(status === "cancelled" ? "Оплата отменена. Можно выбрать тариф снова." : "Telegram не подтвердил оплату. Попробуй ещё раз."); } void receipt.refetch(); }); } catch (error) { setNotice(error instanceof Error ? error.message : "Не удалось открыть счёт"); } }}>Продолжить оплату</button>}<button onClick={support}>Помощь с оплатой</button>{<button onClick={() => { remember(null); setNotice("Можно выбрать тариф снова. Если предыдущий счёт оплачен, подписка активируется автоматически."); }}>Вернуться к тарифам</button>}{receipt.isError && <small>Не удалось проверить статус. Проверь соединение и повтори.</small>}</>}</section>}
      {sbpUrl && receipt.data?.status !== "review" && <section className={styles.notice}><button onClick={() => resumeSbp(sbpUrl)}>Продолжить оплату СБП</button></section>}
      {subjectId && <section className={styles.notice}><p>Показаны тарифы для предмета «{paidSubjectTitles[subjectId]}».</p><button onClick={() => { setParams({}); setCourse(0); }}>Посмотреть все тарифы</button>{subjectId !== "anatomy_tests" && catalog.data.current.access.some(item => item.id === subjectId && item.available) && <button onClick={() => navigate(returnTo)}>Открыть предмет</button>}</section>}
      {catalog.data.sale_until && <section className={styles.sale} role="status">🔥 <strong>−{catalog.data.sale_percent ?? 10}% на все тарифы</strong> до {new Date(catalog.data.sale_until).toLocaleString("ru-RU", { timeZone: "Europe/Moscow", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" })} МСК. Цена уже снижена в оплате СБП и Stars.</section>}
      {!directPlan && <div className={styles.tabs} role="group" aria-label="Тарифы по курсу">{[{id: 1, title: "1 курс"}, {id: 2, title: "2 курс"}, {id: 0, title: "Все тарифы"}].map(item => <button key={item.id} aria-pressed={course === item.id} onClick={() => setCourse(item.id)}>{item.title}</button>)}</div>}
      <div className={styles.plans}>{visiblePlans.map(plan => {
        const current = catalog.data.current.tier_id === plan.id;
        const choice = plan.subject_options.find(option => option.id === chosenSubject(plan));
        const reason = plan.unavailable_reason || choice?.unavailable_reason;
        const missingChoice = plan.subject_options.length > 0 && !choice;
        const upgradeCredit = plan.upgrade_credit_stars ? `${plan.upgrade_credit_stars} Stars` : null;
        const cardClassName = [styles.plan, plan.featured && styles.featured, current && styles.active].filter(Boolean).join(" ");
        return <article key={plan.id} className={cardClassName}>
          <div className={styles.planTop}><span>{current ? "Текущий тариф" : plan.badge || "VMEDA"}</span><span>{term(plan)}</span></div><h2>{plan.title}</h2><div className={styles.price}><strong>{plan.price_stars}</strong>{catalog.data.sale_until && plan.regular_price_stars && plan.regular_price_stars > plan.price_stars && <del>{plan.regular_price_stars}</del>}<span>Telegram Stars</span></div><p className={styles.caption}>Разовая оплата · без автоматических списаний</p>
          {upgradeCredit && <p className={styles.caption}>Учтена оплата недельного доступа · {upgradeCredit}</p>}
          <ul className={styles.benefits}>{plan.benefits.map((benefit, i) => <li key={i}><Check size={16} /><span>{benefit}</span></li>)}</ul>
          {plan.subject_options.length > 0 && <label className={styles.choice}>Выбери предмет<select value={chosenSubject(plan) ?? ""} onChange={event => setChoices({...choices, [plan.id]: event.target.value})}><option value="" disabled>Выбрать предмет</option>{plan.subject_options.map(option => <option key={option.id} value={option.id} disabled={Boolean(option.unavailable_reason)}>{option.title}</option>)}</select></label>}
          <div className={styles.purchase}>
            {catalog.data.sbp_available && plan.price_rub > 0 && <button disabled={busy || Boolean(pending) || Boolean(reason) || missingChoice} onClick={() => void buySbp(plan)}>Оплатить по СБП · {plan.price_rub} ₽</button>}
            <button disabled={busy || Boolean(pending) || Boolean(reason) || missingChoice || !canOpenInvoice()} onClick={() => void buy(plan)}>{current && plan.duration_days ? "Продлить" : current ? "Уже активен" : `Оформить за ${plan.price_stars} Stars`}</button>
            {reason && <small>{reason}</small>}
            {!canOpenInvoice() && <small>Чтобы оплатить, открой miniapp в актуальной версии Telegram.</small>}
          </div>
        </article>;
      })}</div>
      {history.data && history.data.payments.length > 0 && <section className={styles.current}><h2>Мои платежи СБП</h2><p>Счета из бота и miniapp в одной истории.</p><div className={styles.history}>{history.data.payments.map(item => <article key={item.id}><div><strong>{catalog.data.plans.find(plan => plan.id === item.tier_id)?.short ?? "Подписка VMEDA"}</strong><small>{new Date(item.created * 1000).toLocaleDateString("ru-RU")} · {item.amount_minor / 100} ₽</small><span>{item.state === "applied" ? "Оплачено · подписка активирована" : item.state === "review" ? "Оплачено · проверка поддержки" : item.state === "resolved_keep" ? "Оплачено · решение согласовано" : item.state === "creation_rejected" ? "Счёт не создан" : item.state === "creation_closed" ? "Создание сверено поддержкой" : item.state === "creation_unknown" ? "Счёт требует проверки поддержки" : item.state === "failed" || item.state === "cancelled" ? "Счёт не оплачен или отменён" : "Ожидает оплаты"}</span><small className={styles.paymentId}>{item.id}</small></div>{!["applied", "review", "resolved_keep", "creation_unknown", "creation_rejected", "creation_closed", "failed", "cancelled"].includes(item.state) && <button onClick={() => { remember(item.id, item.url ?? undefined); setNotice("Проверяем сохранённый счёт СБП."); void receipt.refetch(); }}>Проверить</button>}</article>)}</div></section>}
      <footer className={styles.footer}><ShieldCheck size={20} /><p>Подписка активируется после подтверждения платежа и действует в боте и мини‑приложении. При продлении новый срок прибавляется к уже оплаченному.</p><button onClick={support}>Помощь с подпиской</button></footer>
    </>}
  </div>;
}
