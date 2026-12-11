import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, BookOpen, ChevronDown, ChevronRight, Search, Ticket } from "lucide-react";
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
  return (
    <div className="screen">
      <BackLink to={SUBJECT}>К биохимии</BackLink>
      <PageHeader title="Зачёт" eyebrow="Биохимия" />
      <div className={styles.panel}>
        <Link className={styles.menuLink} to={QUESTIONS}>
          <BookOpen size={22} aria-hidden="true" /><span>Вопросы<small>Текстовые ответы и схемы</small></span><ChevronRight size={18} aria-hidden="true" />
        </Link>
        <Link className={styles.menuLink} to={`${CREDIT}/tickets`}>
          <Ticket size={22} aria-hidden="true" /><span>Билеты</span><ChevronRight size={18} aria-hidden="true" />
        </Link>
      </div>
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
        <p className={styles.ticketNote}>{catalog.data.source_note} Неполные пункты помечены.</p>
        <div className={styles.panel}>{catalog.data.tickets.map((ticket) => (
          <Link className={styles.menuLink} key={ticket.number} to={`${TICKETS}/${ticket.number}`}>
            <Ticket size={20} aria-hidden="true" />
            <span>Билет {ticket.number}<small>{ticket.status === "confirmed" ? "Подтверждён по фото" : "Восстановлен · требует сверки"}</small></span>
            <ChevronRight size={18} aria-hidden="true" />
          </Link>
        ))}</div>
      </>}
    </div>
  );
}

export function BiochemistryTicketPage() {
  const { number = "" } = useParams();
  const ticketNumber = Number(number);
  const valid = /^[1-9]\d?$/.test(number) && ticketNumber <= 23;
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
    ) : !ticket || !questions.data ? <QuestionSkeleton /> : <>
      <p className={styles.ticketNote}>{ticket.status === "confirmed" ? "Подтверждён по фотографии." : "Восстановлен по закономерности. Сверьте состав билета с кафедральным оригиналом."}</p>
      <ol className={styles.ticketItems}>{ticket.items.map((item) => <li className={styles.panel} key={item.position}>
        <h2>Вопрос {item.position}</h2>
        <p>{item.answer_number ? titles.get(item.answer_number) : item.note}</p>
        {item.note && item.answer_number && <p className={styles.ticketNote}>{item.note}</p>}
        {item.answer_number && <Link className={styles.ticketAnswer} to={`${QUESTIONS}/${item.answer_number}?ticket=${ticketNumber}`}>Читать ответ и смотреть схемы <ChevronRight size={17} aria-hidden="true" /></Link>}
        {item.alternatives?.filter((alternative) => alternative !== item.answer_number).map((alternative) => <Link className={styles.ticketAnswer} key={alternative} to={`${QUESTIONS}/${alternative}?ticket=${ticketNumber}`}>Другой возможный вопрос: {titles.get(alternative)}</Link>)}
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
            <input type="search" aria-label="Поиск вопросов" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Номер или тема вопроса" />
          </label>
          {topics.length === 0 && <StateMessage title="Вопросы не найдены" onRetry={() => setQuery("")} actionLabel="Сбросить поиск" />}
          {topics.map((topic) => {
            const first = topic.questions[0].number;
            const last = topic.questions[topic.questions.length - 1].number;
            const open = Boolean(search) || (openTopics[topic.id] ?? String(topic.id) === (selectedTopic ?? "0"));
            const panelId = `biochemistry-topic-${topic.id}`;
            return (
              <section key={topic.id} className={styles.panel}>
                <h2 className={styles.topicHeading}>
                  <button type="button" className={styles.topic} aria-expanded={open} aria-controls={panelId}
                    onClick={() => setOpenTopics((current) => ({ ...current, [topic.id]: !open }))} disabled={Boolean(search)}>
                    <span>{topic.title}</span><small>{search ? topic.questions.length : `${first}–${last}`}</small>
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
  const ticketPath = fromTicket && /^[1-9]\d?$/.test(fromTicket) && Number(fromTicket) <= 23 ? `${TICKETS}/${fromTicket}` : null;
  const id = Number(number);
  const valid = /^[1-9]\d?$/.test(number) && id <= 65;
  const hasSession = hasContentSession();
  const answer = useQuery({
    queryKey: ["biochemistry-credit-answer", id],
    queryFn: ({ signal }) => fetchBiochemistryCreditAnswer(id, signal),
    enabled: valid && hasSession,
  });
  const question = answer.data;
  const notFound = !valid || (answer.error instanceof ApiError && answer.error.status === 404);
  return (
    <div className="screen">
      <BackLink to={ticketPath ?? (question ? `${QUESTIONS}?topic=${question.topic}` : QUESTIONS)}>{ticketPath ? "К билету" : "К вопросам"}</BackLink>
      {!hasSession ? <TelegramContentGate /> : notFound ? <StateMessage title="Вопрос не найден" /> : answer.isError ? (
        <StateMessage title="Не удалось открыть ответ" body={answer.error.message} onRetry={() => answer.refetch()} />
      ) : !question ? <QuestionSkeleton /> : (
        <>
          <PageHeader title={question.title} eyebrow={`Биохимия · Вопрос ${question.number}`} />
          <article className={`${styles.panel} ${styles.answer}`} aria-label="Ответ">
            {question.paragraphs.map((paragraph, index) => <AnswerParagraph key={index} value={paragraph} />)}
          </article>
          <section aria-label="Схемы" className={styles.diagrams}>
            {question.diagrams.map(({ url, caption, width, height }) => (
              <figure key={url} className={`${styles.panel} ${styles.diagram}`}>
                <AuthenticatedImage src={url} alt={caption} width={width} height={height} className={styles.diagramImage} hintBelow />
                <figcaption>{caption}</figcaption>
              </figure>
            ))}
          </section>
          <nav className={styles.navigation} aria-label="Переход между вопросами">
            {id > 1 && <Link rel="prev" to={`${QUESTIONS}/${id - 1}`}><ArrowLeft size={18} aria-hidden="true" />Предыдущий</Link>}
            {id < 65 && <Link rel="next" to={`${QUESTIONS}/${id + 1}`}>Следующий<ArrowRight size={18} aria-hidden="true" /></Link>}
          </nav>
        </>
      )}
    </div>
  );
}
