import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, BadgeCheck, BookOpen, ChevronDown, ChevronRight, Clock3, FlaskConical, Images, Search, Ticket, X } from "lucide-react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { AuthenticatedImage } from "../components/AuthenticatedImage";
import { PageHeader } from "../components/PageHeader";
import { Skeleton } from "../components/Skeleton";
import { StateMessage } from "../components/StateMessage";
import { TelegramContentGate } from "../components/TelegramContentGate";
import { hasContentSession } from "../lib/api";
import { ApiError, fetchBiochemistryCredit, fetchBiochemistryCreditAnswer, fetchBiochemistryTickets } from "../lib/apiClient";
import { useTelegramBackButton } from "../lib/telegram";
import styles from "./BiochemistryCredit.module.css";

const SUBJECT = "/subjects/biochemistry";
const CREDIT = `${SUBJECT}/credit`;
const QUESTIONS = `${CREDIT}/questions`;
const TICKETS = `${CREDIT}/tickets`;

function BackLink({ to, children }: { to: string; children: string }) {
  const navigate = useNavigate();
  useTelegramBackButton(() => navigate(to));
  return <Link className={styles.back} to={to}><ArrowLeft size={18} aria-hidden="true" />{children}</Link>;
}

function QuestionSkeleton() {
  return <><Skeleton height={30} width="70%" />{[1, 2, 3].map((n) => <Skeleton key={n} height={56} />)}</>;
}

function normalized(value: string) {
  return value.trim().toLocaleLowerCase("ru").replace(/ё/g, "е");
}

function AnswerParagraph({ value }: { value: string }) {
  return <p>{value.split(/(\*\*.+?\*\*)/).map((part, index) =>
    part.startsWith("**") && part.endsWith("**") ? <strong key={index}>{part.slice(2, -2)}</strong> : part
  )}</p>;
}

export function BiochemistryCreditPage() {
  const hasSession = hasContentSession();
  const questions = useQuery({ queryKey: ["biochemistry-credit"], queryFn: ({ signal }) => fetchBiochemistryCredit(signal), enabled: hasSession });
  const tickets = useQuery({ queryKey: ["biochemistry-tickets"], queryFn: ({ signal }) => fetchBiochemistryTickets(signal), enabled: hasSession });
  return (
    <div className="screen">
      <BackLink to={SUBJECT}>К биохимии</BackLink>
      <header className={styles.hero}>
        <span className={styles.heroIcon}><FlaskConical size={22} aria-hidden="true" /></span>
        <span className={styles.heroEyebrow}>Биохимия · Подготовка</span>
        <h1>Зачёт</h1>
        <p>Подготовка по вопросам и билетам. К каждому ответу приложены схемы.</p>
        <div className={styles.heroStats} aria-label="Состав раздела">
          <span><strong>{questions.data?.question_count ?? "—"}</strong> вопросов</span>
          <span><strong>{tickets.data?.ticket_count ?? "—"}</strong> билета</span>
        </div>
      </header>
      <nav className={styles.menuGrid} aria-label="Разделы зачёта">
        <Link className={`${styles.panel} ${styles.menuLink}`} to={QUESTIONS}>
          <span className={styles.menuIcon}><BookOpen size={22} aria-hidden="true" /></span>
          <span>Вопросы<small>Ответы по темам и схемы</small></span><ChevronRight size={18} aria-hidden="true" />
        </Link>
        <Link className={`${styles.panel} ${styles.menuLink}`} to={TICKETS}>
          <span className={styles.menuIcon}><Ticket size={22} aria-hidden="true" /></span>
          <span>Билеты<small>Три вопроса в каждом билете</small></span><ChevronRight size={18} aria-hidden="true" />
        </Link>
      </nav>
    </div>
  );
}

export function BiochemistryTicketsPage() {
  const hasSession = hasContentSession();
  const catalog = useQuery({ queryKey: ["biochemistry-tickets"], queryFn: ({ signal }) => fetchBiochemistryTickets(signal), enabled: hasSession });
  return (
    <div className="screen">
      <BackLink to={CREDIT}>К зачёту</BackLink>
      <PageHeader title="Билеты" eyebrow="Биохимия · Зачёт" meta={catalog.data ? `${catalog.data.ticket_count} билета` : undefined} />
      {!hasSession && <TelegramContentGate />}
      {hasSession && catalog.isLoading && <QuestionSkeleton />}
      {catalog.isError && <StateMessage title="Не удалось загрузить билеты" body={catalog.error.message} onRetry={() => catalog.refetch()} />}
      {catalog.data && <>
        <p className={styles.ticketNote}>{catalog.data.source_note}</p>
        {(["confirmed", "unverified"] as const).map((status) => {
          const group = catalog.data.tickets.filter((ticket) => ticket.status === status);
          if (!group.length) return null;
          const verified = status === "confirmed";
          return <section key={status} aria-label={verified ? "Подтверждённые билеты" : "Прошлогодние билеты"}>
            <h2 className={styles.groupHeading}>{verified ? <BadgeCheck size={19} aria-hidden="true" /> : <Clock3 size={19} aria-hidden="true" />}{verified ? "Подтверждённые" : "Пока не проверены"}<small>{group.length}</small></h2>
            <div className={styles.panel}>{group.map((ticket) => (
              <Link className={styles.menuLink} key={ticket.number} to={`${TICKETS}/${ticket.number}`}>
                <span className={styles.ticketNumber}>{ticket.number}</span>
                <span>Билет {ticket.number}<small>{verified ? "Состав подтверждён" : "Прошлогодний перечень"}</small></span>
                <ChevronRight size={18} aria-hidden="true" />
              </Link>
            ))}</div>
          </section>;
        })}
      </>}
    </div>
  );
}

export function BiochemistryTicketPage() {
  const { number = "" } = useParams();
  const ticketNumber = Number(number);
  const valid = /^[1-9]\d*$/.test(number) && Number.isSafeInteger(ticketNumber);
  const hasSession = hasContentSession();
  const tickets = useQuery({ queryKey: ["biochemistry-tickets"], queryFn: ({ signal }) => fetchBiochemistryTickets(signal), enabled: hasSession && valid });
  const questions = useQuery({ queryKey: ["biochemistry-credit"], queryFn: ({ signal }) => fetchBiochemistryCredit(signal), enabled: hasSession && valid });
  const ticket = tickets.data?.tickets.find((item) => item.number === ticketNumber);
  const titles = new Map(questions.data?.topics.flatMap((topic) => topic.questions.map((question) => [question.number, question.title] as const)) ?? []);
  return <div className="screen">
    <BackLink to={TICKETS}>К билетам</BackLink>
    <PageHeader title={`Билет ${number}`} eyebrow="Биохимия · Зачёт" />
    {!hasSession ? <TelegramContentGate /> : !valid ? <StateMessage title="Билет не найден" /> : tickets.isError || questions.isError ? (
      <StateMessage title="Не удалось открыть билет" body={(tickets.error || questions.error)?.message} onRetry={() => { tickets.refetch(); questions.refetch(); }} />
    ) : tickets.data && !ticket ? <StateMessage title="Билет не найден" /> : !ticket || !questions.data ? <QuestionSkeleton /> : <>
      <div className={`${styles.statusCard} ${ticket.status === "confirmed" ? styles.statusConfirmed : styles.statusUnverified}`}>
        {ticket.status === "confirmed" ? <BadgeCheck size={21} aria-hidden="true" /> : <Clock3 size={21} aria-hidden="true" />}
        <span>{ticket.status === "confirmed" ? "Состав билета подтверждён" : "Прошлогодний билет · состав пока не проверен"}</span>
      </div>
      <ol className={styles.ticketItems}>{ticket.items.map((item) => <li className={styles.panel} key={item.position}>
        <h2><span className={styles.itemNumber}>{item.position}</span>Вопрос {item.position}</h2>
        <p>{item.wording ?? (item.answer_number ? titles.get(item.answer_number) : item.note)}</p>
        {item.note && item.answer_number && <p className={styles.ticketNote}>{item.note}</p>}
        {item.answer_number && <Link className={styles.ticketAnswer} to={`${QUESTIONS}/${item.answer_number}?ticket=${ticketNumber}`}>Открыть ответ и схемы <ChevronRight size={17} aria-hidden="true" /></Link>}
        {item.alternatives?.filter((alternative) => alternative !== item.answer_number).map((alternative) => <Link className={styles.ticketAlternative} key={alternative} to={`${QUESTIONS}/${alternative}?ticket=${ticketNumber}`}>Другой возможный вопрос: {titles.get(alternative)}</Link>)}
      </li>)}</ol>
    </>}
  </div>;
}

export function BiochemistryQuestionsPage() {
  const [query, setQuery] = useState("");
  const [params] = useSearchParams();
  const selectedTopic = params.get("topic");
  const [openTopics, setOpenTopics] = useState<Record<number, boolean>>({});
  const hasSession = hasContentSession();
  const catalog = useQuery({ queryKey: ["biochemistry-credit"], queryFn: ({ signal }) => fetchBiochemistryCredit(signal), enabled: hasSession });
  const search = normalized(query);
  const topics = catalog.data?.topics.map((topic) => ({
    ...topic,
    questions: topic.questions.filter((q) => /^\d+$/.test(search)
      ? q.number === Number(search) : normalized(`${q.short_title} ${q.title}`).includes(search)),
  })).filter((topic) => topic.questions.length > 0) ?? [];
  return (
    <div className="screen">
      <BackLink to={CREDIT}>К зачёту</BackLink>
      <PageHeader title="Вопросы к зачёту" eyebrow="Биохимия" meta={catalog.data ? `${catalog.data.question_count} вопросов` : undefined} />
      {!hasSession && <TelegramContentGate />}
      {hasSession && catalog.isLoading && <QuestionSkeleton />}
      {catalog.isError && <StateMessage title="Не удалось загрузить вопросы" body={catalog.error.message} onRetry={() => catalog.refetch()} />}
      {catalog.data && (
        <>
          <label className={styles.search}>
            <Search size={20} aria-hidden="true" />
            <input type="search" aria-label="Поиск вопросов" value={query} onChange={(event) => { setQuery(event.target.value); setOpenTopics({}); }} placeholder="Номер или тема вопроса" />
            {query && <button type="button" className={styles.clearSearch} aria-label="Очистить поиск" onClick={() => { setQuery(""); setOpenTopics({}); }}><X size={18} aria-hidden="true" /></button>}
          </label>
          {topics.length === 0 && <StateMessage title="Вопросы не найдены" onRetry={() => setQuery("")} actionLabel="Сбросить поиск" />}
          {topics.map((topic) => {
            const open = openTopics[topic.id] ?? (Boolean(search) || String(topic.id) === (selectedTopic ?? "0"));
            const panelId = `biochemistry-topic-${topic.id}`;
            return (
              <section key={topic.id} className={styles.panel}>
                <h2 className={styles.topicHeading}>
                  <button type="button" className={styles.topic} aria-expanded={open} aria-controls={panelId}
                    onClick={() => setOpenTopics((current) => ({ ...current, [topic.id]: !open }))}>
                    <span>{topic.title}</span><small>{topic.questions.length} вопросов</small>
                    <ChevronDown size={18} aria-hidden="true" />
                  </button>
                </h2>
                <ol className={styles.questions} id={panelId} hidden={!open}>
                  {topic.questions.map((question) => (
                    <li key={question.number}>
                      <Link className={styles.question} to={`${QUESTIONS}/${question.number}`}>
                        <span className={styles.number}>{question.number}</span>
                        <span>{question.title}</span><ChevronRight size={17} aria-hidden="true" />
                      </Link>
                    </li>
                  ))}
                </ol>
              </section>
            );
          })}
        </>
      )}
    </div>
  );
}

export function BiochemistryAnswerPage() {
  const { number = "" } = useParams();
  const [params] = useSearchParams();
  const fromTicket = params.get("ticket");
  const ticketNumber = fromTicket && /^[1-9]\d*$/.test(fromTicket) && Number.isSafeInteger(Number(fromTicket)) ? Number(fromTicket) : null;
  const ticketPath = ticketNumber ? `${TICKETS}/${ticketNumber}` : null;
  const id = Number(number);
  const valid = /^[1-9]\d*$/.test(number) && Number.isSafeInteger(id);
  const hasSession = hasContentSession();
  const answer = useQuery({
    queryKey: ["biochemistry-credit-answer", id],
    queryFn: ({ signal }) => fetchBiochemistryCreditAnswer(id, signal),
    enabled: valid && hasSession,
  });
  const catalog = useQuery({ queryKey: ["biochemistry-credit"], queryFn: ({ signal }) => fetchBiochemistryCredit(signal), enabled: valid && hasSession });
  const tickets = useQuery({ queryKey: ["biochemistry-tickets"], queryFn: ({ signal }) => fetchBiochemistryTickets(signal), enabled: valid && hasSession && ticketNumber !== null });
  const question = answer.data;
  const notFound = !valid || (answer.error instanceof ApiError && answer.error.status === 404);
  const ticketIds = tickets.data?.tickets.find((ticket) => ticket.number === ticketNumber)?.items.flatMap((item) => item.answer_number ? [item.answer_number] : []);
  const topicIds = catalog.data?.topics.find((topic) => topic.id === question?.topic)?.questions.map((item) => item.number);
  const navigationIds = ticketNumber ? ticketIds : topicIds;
  const position = navigationIds?.indexOf(id) ?? -1;
  const previous = position > 0 ? navigationIds?.[position - 1] : null;
  const next = position >= 0 ? navigationIds?.[position + 1] : null;
  const answerPath = (target: number) => `${QUESTIONS}/${target}${ticketNumber ? `?ticket=${ticketNumber}` : ""}`;
  return (
    <div className="screen">
      <BackLink to={ticketPath ?? (question ? `${QUESTIONS}?topic=${question.topic}` : QUESTIONS)}>{ticketPath ? "К билету" : "К вопросам"}</BackLink>
      {!hasSession ? <TelegramContentGate /> : notFound ? <StateMessage title="Вопрос не найден" /> : answer.isError ? (
        <StateMessage title="Не удалось открыть ответ" body={answer.error.message} onRetry={() => answer.refetch()} />
      ) : !question ? <QuestionSkeleton /> : (
        <>
          <PageHeader title={question.title} eyebrow={`Биохимия · Вопрос ${question.number}`} />
          <h2 className={styles.sectionHeading}>Ответ</h2>
          <article className={`${styles.panel} ${styles.answer}`} aria-label="Ответ">
            {question.paragraphs.map((paragraph, index) => <AnswerParagraph key={index} value={paragraph} />)}
          </article>
          {question.diagrams.length > 0 && <section aria-label="Схемы" className={styles.diagrams}>
            <h2 className={styles.sectionHeading}><Images size={19} aria-hidden="true" />Схемы</h2>
            {question.diagrams.map(({ url, caption, width, height }) => (
              <figure key={url} className={`${styles.panel} ${styles.diagram}`}>
                <AuthenticatedImage src={url} alt={caption} width={width} height={height} className={styles.diagramImage} hintBelow />
                <figcaption>{caption}</figcaption>
              </figure>
            ))}
          </section>}
          <nav className={styles.navigation} aria-label="Переход между вопросами">
            {previous && <Link rel="prev" to={answerPath(previous)}><ArrowLeft size={18} aria-hidden="true" />Предыдущий</Link>}
            {next && <Link rel="next" to={answerPath(next)}>Следующий<ArrowRight size={18} aria-hidden="true" /></Link>}
          </nav>
        </>
      )}
    </div>
  );
}
