import { useCallback, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  BookOpenCheck,
  Check,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  Eye,
  RefreshCw,
  Shuffle,
  Target,
} from "lucide-react";
import { useNavigate } from "react-router-dom";
import {
  answerAnatomyRun,
  fetchUnfinishedAnatomyRuns,
  fetchAnatomyRun,
  finishAnatomyRun,
  startAnatomyRun,
  fetchAnatomyPreferences,
  setAnatomyPreferences,
  fetchAnatomyRatings,
  fetchAnatomyExamParts,
  hasContentSession,
} from "../lib/api";
import type { AnatomyExamAnswerResult, AnatomyExamPart, AnatomyExamQuestion, AnatomyRun } from "../lib/types";
import { hapticImpact, hapticSelection, useTelegramBackButton } from "../lib/telegram";
import { Card, PressableCard } from "../components/Card";
import { Icon } from "../components/Icon";
import { ProgressBar } from "../components/ProgressBar";
import { ResultGauge } from "../components/ResultGauge";
import { Skeleton } from "../components/Skeleton";
import { StateMessage } from "../components/StateMessage";
import styles from "./AnatomyExam.module.css";

type Phase = "menu" | "quiz" | "result";
type RunMode = "standard" | "mistakes";
type RunSource =
  | { kind: "part"; partId: number; title: string }
  | { kind: "flash" | "exam"; title: string };

interface Mistake {
  question: AnatomyExamQuestion;
}

interface AnsweredQuestion {
  selectedIndex: number;
  result: AnatomyExamAnswerResult;
}

function resultFeedback(percent: number): { emoji: string; title: string; text: string } {
  if (percent >= 90) return { emoji: "🏅", title: "Отличный результат", text: "Материал усвоен уверенно." };
  if (percent >= 75) return { emoji: "💪", title: "Хорошая работа", text: "Закрепи ошибки — и результат станет ещё выше." };
  if (percent >= 60) return { emoji: "📚", title: "База уже есть", text: "Пройди работу над ошибками и укрепи слабые темы." };
  return { emoji: "🧠", title: "Нужна отработка", text: "Разбери ошибки с пояснениями и повтори попытку." };
}

function examGrade(correct: number): number {
  if (correct >= 91) return 5;
  if (correct >= 71) return 4;
  if (correct >= 51) return 3;
  return 2;
}

function examFeedback(correct: number): { emoji: string; title: string; text: string } {
  const grade = examGrade(correct);
  if (grade === 5) return { emoji: "🏅", title: "Отлично", text: "Экзамен пройден на пять." };
  if (grade === 4) return { emoji: "💪", title: "Хорошо", text: "Разбери ошибки и попробуй выйти на пять." };
  if (grade === 3) return { emoji: "📚", title: "Удовлетворительно", text: "Повтори слабые темы и закрепи ошибки." };
  return { emoji: "🧠", title: "Нужна подготовка", text: "Разбери ошибки и повтори экзамен." };
}

export function AnatomyExamPage() {
  const navigate = useNavigate();
  const hasSession = hasContentSession();
  const queryClient = useQueryClient();
  const [runId, setRunId] = useState<string | null>(null);
  const [runKind, setRunKind] = useState<AnatomyRun["kind"]>("part");
  const [isFinished, setIsFinished] = useState(false);
  const [reviewingResult, setReviewingResult] = useState(false);
  const [ratingKind, setRatingKind] = useState<"part" | "flash" | null>(null);
  const preferencesQuery = useQuery({queryKey: ['anatomy-preferences'], queryFn: fetchAnatomyPreferences, enabled: hasSession});
  const preferencesMutation = useMutation({mutationFn: setAnatomyPreferences, onSuccess: (data) => queryClient.setQueryData(['anatomy-preferences'], data)});
  const rating = preferencesQuery.data?.rating ?? false;
  const ratingsQuery = useQuery({queryKey: ['anatomy-ratings', ratingKind], queryFn: () => fetchAnatomyRatings(ratingKind!), enabled: hasSession && ratingKind !== null});
  const requestBusy = useRef(false);
  const [retryOption, setRetryOption] = useState<number | null>(null);
  const unfinishedQuery = useQuery({queryKey: ['anatomy-unfinished'], queryFn: fetchUnfinishedAnatomyRuns, enabled: hasSession});
  const [phase, setPhase] = useState<Phase>("menu");
  const [mode, setMode] = useState<RunMode>("standard");
  const [source, setSource] = useState<RunSource | null>(null);
  const [questions, setQuestions] = useState<AnatomyExamQuestion[]>([]);
  const [index, setIndex] = useState(0);
  const [selectedIndex, setSelectedIndex] = useState<number | null>(null);
  const [answer, setAnswer] = useState<AnatomyExamAnswerResult | null>(null);
  const [answerHistory, setAnswerHistory] = useState<Record<number, AnsweredQuestion>>({});
  const [answeredCount, setAnsweredCount] = useState(0);
  const [correctCount, setCorrectCount] = useState(0);
  const [mistakes, setMistakes] = useState<Mistake[]>([]);
  const [loadingRun, setLoadingRun] = useState(false);
  const [checking, setChecking] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);

  const partsQuery = useQuery({
    queryKey: ["anatomy-exam-parts"],
    queryFn: fetchAnatomyExamParts,
    enabled: hasSession,
  });

  const leaveRun = useCallback(() => {
    if (requestBusy.current) return;
    setPhase("menu");
    setRunError(null);
    void queryClient.invalidateQueries({queryKey: ['anatomy-unfinished']});
  }, [queryClient]);
  const handleBack = useCallback(() => {
    if (phase === "menu") navigate("/subjects/anatomy");
    else leaveRun();
  }, [leaveRun, navigate, phase]);
  useTelegramBackButton(handleBack);

  const applyRun = useCallback((run: AnatomyRun) => {
    const history = Object.fromEntries(run.answers.map((saved) => [
      saved.position,
      {
        selectedIndex: saved.selectedIndex,
        result: {
          correct: saved.correct,
          correctIndex: saved.correctIndex,
          correctLetter: saved.correctLetter,
          correctText: saved.correctText,
          explanation: saved.explanation,
          wrongExplanation: saved.wrongExplanation,
          correctExplanation: saved.correctExplanation,
          sourceWarning: saved.sourceWarning,
        },
      },
    ])) as Record<number, AnsweredQuestion>;
    const resumeIndex = run.finished_at
      ? Math.max(0, run.questions.length - 1)
      : Math.min(run.answered, Math.max(0, run.questions.length - 1));
    const resumedAnswer = history[resumeIndex];
    setRetryOption(null);
    setRunId(run.id);
    setRunKind(run.kind);
    setIsFinished(Boolean(run.finished_at));
    setReviewingResult(false);
    setQuestions(run.questions);
    setMode(run.kind === "mistakes" ? "mistakes" : "standard");
    setIndex(resumeIndex);
    setAnswerHistory(history);
    setAnsweredCount(run.answered);
    setSelectedIndex(resumedAnswer?.selectedIndex ?? null);
    setAnswer(resumedAnswer?.result ?? null);
    setCorrectCount(run.correct);
    setMistakes(run.answers.filter((item) => !item.correct).map((item) => ({question: run.questions[item.position]})));
    setRunError(null);
    setPhase(run.finished_at ? "result" : "quiz");
  }, []);

  const startRun = useCallback(async (nextSource: RunSource) => {
    if (requestBusy.current) return;
    requestBusy.current = true;
    setLoadingRun(true);
    setRunError(null);
    try {
      const run = await startAnatomyRun(nextSource.kind, nextSource.kind === "part" ? nextSource.partId : undefined, rating);
      setSource(nextSource);
      applyRun(run);
      void queryClient.invalidateQueries({queryKey: ['anatomy-unfinished']});
      hapticSelection();
    } catch (error) {
      setRunError(error instanceof Error ? error.message : "Не удалось загрузить вопросы. Повтори попытку.");
    } finally {
      requestBusy.current = false;
      setLoadingRun(false);
    }
  }, [applyRun, queryClient, rating]);

  async function resumeRun(savedId: string) {
    if (requestBusy.current) return;
    requestBusy.current = true;
    setLoadingRun(true);
    setRunError(null);
    try {
      setSource(null);
      applyRun(await fetchAnatomyRun(savedId));
      hapticSelection();
    } catch (error) {
      setRunError(error instanceof Error ? error.message : "Не удалось продолжить попытку.");
      void unfinishedQuery.refetch();
    } finally {
      requestBusy.current = false;
      setLoadingRun(false);
    }
  }

  async function startMistakeWork(fromRunId?: string) {
    if (requestBusy.current) return;
    requestBusy.current = true;
    setLoadingRun(true);
    try {
      const run = await startAnatomyRun("mistakes", undefined, false, fromRunId);
      setSource(null);
      applyRun(run);
      void queryClient.invalidateQueries({queryKey: ['anatomy-unfinished']});
      hapticSelection();
    } catch (error) {
      setRunError(error instanceof Error ? error.message : "Не удалось загрузить ошибки.");
    } finally {
      requestBusy.current = false;
      setLoadingRun(false);
    }
  }

  async function finishRun() {
    if (!runId || !answeredCount || requestBusy.current || isFinished) return;
    requestBusy.current = true;
    setLoadingRun(true);
    setRunError(null);
    try {
      applyRun(await finishAnatomyRun(runId));
      window.scrollTo({ top: 0, behavior: "instant" });
      void queryClient.invalidateQueries({queryKey: ['anatomy-unfinished']});
      for (const key of ['anatomy-ratings', 'learning', 'dashboard']) void queryClient.invalidateQueries({queryKey: [key]});
    } catch (error) {
      setRunError(error instanceof Error ? error.message : "Не удалось завершить попытку. Ответы сохранены.");
    } finally {
      requestBusy.current = false;
      setLoadingRun(false);
    }
  }

  async function selectAnswer(optionIndex: number) {
    const question = questions[index];
    if (!question || !runId || index !== answeredCount || answerHistory[index]
      || selectedIndex !== null || requestBusy.current
      || (retryOption !== null && retryOption !== optionIndex)) return;
    requestBusy.current = true;
    setSelectedIndex(optionIndex);
    setChecking(true);
    setRunError(null);
    try {
      const result = await answerAnatomyRun(runId!, index, optionIndex);
      setRetryOption(null);
      setAnswer(result);
      setAnswerHistory((history) => ({...history, [index]: {selectedIndex: optionIndex, result}}));
      setAnsweredCount((value) => Math.max(value, index + 1));
      if (index + 1 === questions.length) setIsFinished(true);
      for (const key of ['anatomy-unfinished', 'anatomy-ratings', 'learning', 'dashboard']) void queryClient.invalidateQueries({queryKey: [key]});
      if (result.correct) {
        setCorrectCount((value) => value + 1);
        hapticImpact("light");
      } else {
        setMistakes((items) => [...items, { question }]);
        hapticImpact("heavy");
      }
    } catch (error) {
      console.error("Не удалось проверить ответ", error);
      setRetryOption(optionIndex);
      setSelectedIndex(null);
      setRunError("Ответ не получен. Повтори тот же вариант — результат сохранится один раз.");
      hapticImpact("heavy");
    } finally {
      requestBusy.current = false;
      setChecking(false);
    }
  }

  function openQuestion(position: number) {
    if (requestBusy.current || position < 0 || position >= questions.length || position > answeredCount) return;
    const saved = answerHistory[position];
    setIndex(position);
    setSelectedIndex(saved?.selectedIndex ?? null);
    setAnswer(saved?.result ?? null);
    setRetryOption(null);
    setRunError(null);
    hapticSelection();
  }

  function previousQuestion() {
    if (index > 0) openQuestion(index - 1);
  }

  function nextQuestion() {
    if (!answer) return;
    if (isFinished && index + 1 >= answeredCount) {
      window.scrollTo({ top: 0, behavior: "instant" });
      setPhase("result");
      return;
    }
    openQuestion(index + 1);
  }

  function reviewCompletedRun() {
    if (!answeredCount) return;
    setReviewingResult(true);
    setPhase("quiz");
    openQuestion(Math.min(answeredCount, questions.length) - 1);
  }

  if (!hasSession) {
    return (
      <div className="screen">
        <StateMessage
          icon={BookOpenCheck}
          title="Открой тест из Telegram"
          body="Экзаменационный банк защищён сессией бота. Вернись в VMEDA и открой Mini App из меню."
          onRetry={() => navigate("/subjects/anatomy")}
          actionLabel="К анатомии"
        />
      </div>
    );
  }

  if (phase === "menu") {
    if (partsQuery.isLoading) {
      return (
        <div className="screen">
          <Skeleton height={180} radius="22px" />
          {Array.from({ length: 5 }).map((_, item) => <Skeleton key={item} height={86} radius="16px" />)}
        </div>
      );
    }
    if (partsQuery.isError || !partsQuery.data) {
      return (
        <div className="screen">
          <StateMessage title="Тесты не загрузились" body="Проверь соединение с интернетом." onRetry={() => partsQuery.refetch()} />
        </div>
      );
    }
    return (
      <div className="screen">
        <AnatomyExamMenu parts={partsQuery.data} loading={loadingRun} error={runError} onStart={startRun}>
          {unfinishedQuery.isError && <StateMessage title="Не удалось загрузить сохранённые попытки" onRetry={() => unfinishedQuery.refetch()} />}
          {unfinishedQuery.data && unfinishedQuery.data.length > 0 && <Card className={styles.savedRunsCard}>
            <h2>Сохранённые попытки</h2>
            {unfinishedQuery.data.map((saved) => <button key={saved.id} type="button" className={styles.savedRunButton} disabled={loadingRun} onClick={() => resumeRun(saved.id)}>
              <span><strong>{saved.title}</strong><small>Решено {saved.answered} из {saved.total} · продолжить с вопроса {saved.answered + 1}</small></span>
              <Icon icon={ChevronRight} size={18} />
            </button>)}
          </Card>}
          <Card className={styles.settingsCard}>
            <label className={styles.switchRow}>
              <input type="checkbox" role="switch" aria-label="Участвовать в рейтинге" checked={rating} disabled={!preferencesQuery.data || preferencesMutation.isPending} onChange={(event) => preferencesMutation.mutate(event.target.checked)} />
              <span className={styles.switchTrack} aria-hidden="true"><span /></span>
              <span><strong>Участвовать в рейтинге</strong><small>Завершённые части учитываются в общем рейтинге</small></span>
            </label>
            {(preferencesQuery.isError || preferencesMutation.isError) && <StateMessage title="Не удалось сохранить режим рейтинга" onRetry={() => preferencesQuery.refetch()} />}
            <div className={styles.ratingTabs} aria-label="Общие рейтинги">
              <button type="button" aria-pressed={ratingKind === 'part'} className={ratingKind === 'part' ? styles.ratingTabActive : undefined} onClick={() => setRatingKind(ratingKind === 'part' ? null : 'part')}>Рейтинг частей</button>
              <button type="button" aria-pressed={ratingKind === 'flash'} className={ratingKind === 'flash' ? styles.ratingTabActive : undefined} onClick={() => setRatingKind(ratingKind === 'flash' ? null : 'flash')}>Рейтинг флэш-теста</button>
            </div>
            {ratingKind && <section className={styles.ranking}>
              <h2>{ratingKind === 'part' ? 'Рейтинг частей' : 'Рейтинг флэш-теста'}</h2>
              {ratingsQuery.isLoading && <Skeleton height={60} />}
              {ratingsQuery.isError && <StateMessage title="Рейтинг временно недоступен" onRetry={() => ratingsQuery.refetch()} />}
              {ratingsQuery.data && <>
                <p>{ratingsQuery.data.own_rank ? `Твоё место: ${ratingsQuery.data.own_rank}` : 'Заверши тест, чтобы попасть в рейтинг.'}</p>
                <ol>{ratingsQuery.data.entries.map((entry) => <li key={entry.rank}>
                  <span className={styles.rankNumber}>{entry.rank}</span>
                  <div><strong>{entry.name}</strong><small>{entry.correct ?? entry.best_correct} из {entry.total ?? entry.best_total} · попыток: {entry.attempts}</small></div>
                </li>)}</ol>
              </>}
            </section>}
          </Card>
          <button type="button" className={styles.secondaryButton} disabled={loadingRun} onClick={() => startMistakeWork()}><Icon icon={Target} size={18} />Повторить сохранённые ошибки</button>
        </AnatomyExamMenu>
      </div>
    );
  }

  if (phase === "result") {
    const percent = answeredCount ? Math.round((correctCount / answeredCount) * 100) : 0;
    const feedback = runKind === "exam" && answeredCount === 100
      ? examFeedback(correctCount)
      : resultFeedback(percent);
    return (
      <div className="screen">
        {runError && <p role="alert">{runError}</p>}
        <Card className={styles.resultCard}>
          <ResultGauge percent={percent} animate={!reviewingResult} />
          <div className={styles.resultHeading}>
            <span aria-hidden="true">{feedback.emoji}</span>
            <div>
              <h1>{mode === "mistakes" && mistakes.length === 0 ? "Все ошибки исправлены" : feedback.title}</h1>
              <p>{mode === "mistakes" && mistakes.length === 0 ? "Отлично: повторная попытка пройдена без ошибок." : feedback.text}</p>
            </div>
          </div>
          <div className={styles.resultStats}>
            <div><strong>{answeredCount}</strong><span>решено</span></div>
            <div><strong className={styles.successText}>{correctCount}</strong><span>верно</span></div>
            <div><strong className={mistakes.length ? styles.dangerText : ""}>{mistakes.length}</strong><span>ошибок</span></div>
          </div>
          {runKind === "exam" && answeredCount === 100 && (
            <div className={styles.examGrade}>
              <strong>Оценка {examGrade(correctCount)}</strong>
              <span>{correctCount} правильных из 100 · 5: от 91 · 4: от 71 · 3: от 51</span>
            </div>
          )}
          {answeredCount < questions.length && <p className={styles.partialNote}>Результат по {answeredCount} из {questions.length} вопросов. Неотвеченные вопросы не считаются ошибками. Неполная попытка не попадает в рейтинг части.</p>}
        </Card>

        {answeredCount > 0 && (
          <button type="button" className={styles.secondaryButton} onClick={reviewCompletedRun}>
            <Icon icon={Eye} size={18} />
            Посмотреть ответы
          </button>
        )}
        {mistakes.length > 0 && (
          <button type="button" className={styles.primaryButton} disabled={loadingRun} onClick={() => startMistakeWork(runId ?? undefined)}>
            <Icon icon={Target} size={18} />
            Работа над ошибками · {mistakes.length}
          </button>
        )}
        {source && (
          <button type="button" className={styles.secondaryButton} onClick={() => startRun(source)} disabled={loadingRun}>
            <Icon icon={RefreshCw} size={17} />
            {loadingRun ? "Загружаем…" : "Пройти тест заново"}
          </button>
        )}
        <button type="button" className={styles.textButton} onClick={leaveRun}>Выбрать другую часть</button>
        {runError && <p className={styles.errorText}>{runError}</p>}
      </div>
    );
  }

  const question = questions[index];
  if (!question) {
    return <div className="screen"><StateMessage title="Вопросы не найдены" onRetry={leaveRun} actionLabel="К списку тестов" /></div>;
  }
  const wrongCount = answeredCount - correctCount;
  const isReviewing = index < answeredCount;
  const canMoveForward = index < Math.min(isFinished ? answeredCount - 1 : answeredCount, questions.length - 1);
  const forwardLabel = index + 1 === answeredCount && answeredCount < questions.length
    ? "К текущему"
    : "Вперёд";

  return (
    <div className={["screen", styles.quizScreen].join(" ")}>
      <div className={styles.quizTop}>
        <div className={styles.quizMeta}>
          <span>{mode === "mistakes" ? "Работа над ошибками" : source?.title ?? (runKind === "flash" ? "Тренировка · флеш-тест" : runKind === "exam" ? "Экзамен" : "Тематическая часть")}</span>
          <strong>{index + 1} / {questions.length}</strong>
        </div>
        <ProgressBar percent={(answeredCount / questions.length) * 100} color="var(--academic-blue)" label="Прогресс теста" />
        <div className={styles.liveStats}>
          <span><i className={styles.successDot} />Верно {correctCount}</span>
          <span><i className={styles.dangerDot} />Ошибок {wrongCount}</span>
          <span>№{question.num} в банке</span>
        </div>
        <nav className={styles.questionNavigation} aria-label="Навигация по вопросам">
          <button type="button" onClick={previousQuestion} disabled={index === 0 || checking} aria-label="Предыдущий вопрос">
            <Icon icon={ChevronLeft} size={18} />
            Назад
          </button>
          <span className={isReviewing ? styles.reviewBadge : undefined} aria-live="polite">
            {isReviewing ? "Просмотр ответа" : "Текущий вопрос"}
          </span>
          <button type="button" onClick={nextQuestion} disabled={!canMoveForward || checking} aria-label={forwardLabel === "К текущему" ? "Вернуться к текущему вопросу" : "Следующий отвеченный вопрос"}>
            {forwardLabel}
            <Icon icon={ChevronRight} size={18} />
          </button>
        </nav>
      </div>

      <Card className={styles.questionCard}>
        <span className={styles.questionEyebrow}>{isReviewing ? "Ответ уже зафиксирован" : "Выбери один правильный ответ"}</span>
        <h1>{question.question}</h1>
      </Card>

      <div className={styles.options} role="radiogroup" aria-label="Варианты ответа">
        {question.options.map((option, optionIndex) => {
          const isSelected = selectedIndex === optionIndex;
          const isCorrect = answer?.correctIndex === optionIndex;
          const isWrong = Boolean(answer && isSelected && !answer.correct);
          const className = [
            styles.option,
            isCorrect ? styles.optionCorrect : "",
            isWrong ? styles.optionWrong : "",
            selectedIndex !== null && !isSelected && !isCorrect ? styles.optionMuted : "",
          ].filter(Boolean).join(" ");
          return (
            <button
              key={question.optionLetters[optionIndex] ?? optionIndex}
              type="button"
              className={className}
              role="radio"
              aria-checked={isSelected}
              disabled={selectedIndex !== null || checking || (retryOption !== null && retryOption !== optionIndex)}
              onClick={() => selectAnswer(optionIndex)}
            >
              <span className={styles.optionLetter}>{question.optionLetters[optionIndex]?.toUpperCase()}</span>
              <span>{option}</span>
              {isCorrect && <Icon icon={Check} size={18} />}
              {isWrong && <Icon icon={CircleAlert} size={18} />}
            </button>
          );
        })}
      </div>

      {checking && <p className={styles.checkingText}>Проверяем ответ…</p>}
      {runError && <p className={styles.errorText}>{runError}</p>}
      {answer && (
        <div className={[styles.answerPanel, answer.correct ? styles.answerCorrect : styles.answerWrong].join(" ")}>
          <strong>{answer.correct ? "Верно" : `Правильный ответ: ${answer.correctLetter.toUpperCase()}. ${answer.correctText}`}</strong>
          {!answer.correct && (
            <div className={styles.explanation}>
              <section className={styles.explanationBlock}>
                <span className={styles.wrongReasonTitle}><Icon icon={CircleAlert} size={16} /> Почему выбранный ответ неверен</span>
                <p>{answer.wrongExplanation}</p>
              </section>
              <section className={styles.explanationBlock}>
                <span className={styles.correctReasonTitle}><Icon icon={BookOpenCheck} size={16} /> Почему правильный ответ верен</span>
                <p>{answer.correctExplanation || answer.explanation}</p>
              </section>
              {answer.sourceWarning && (
                <aside className={styles.sourceWarning}>
                  <strong>Примечание к исходному вопросу</strong>
                  <p>{answer.sourceWarning}</p>
                </aside>
              )}
            </div>
          )}
        </div>
      )}
      {answer && (
        <button type="button" className={styles.primaryButton} onClick={nextQuestion}>
          {isFinished && index + 1 >= answeredCount ? "К результату" : "Следующий вопрос"}
          <Icon icon={ArrowRight} size={18} />
        </button>
      )}
      {!isFinished && <div className={styles.runActions}>
        {answeredCount > 0 && runKind === "part" && <button type="button" className={styles.secondaryButton} disabled={loadingRun || checking} onClick={finishRun}>Завершить и проверить {answeredCount} ответов</button>}
        <button type="button" className={styles.textButton} disabled={loadingRun || checking} onClick={leaveRun}>Сохранить и продолжить позже</button>
      </div>}
    </div>
  );
}

function AnatomyExamMenu({
  parts,
  loading,
  error,
  onStart,
  children,
}: {
  parts: AnatomyExamPart[];
  loading: boolean;
  error: string | null;
  onStart: (source: RunSource) => void;
  children?: ReactNode;
}) {
  const total = parts.reduce((sum, part) => sum + part.questionCount, 0);
  return (
    <div className={styles.menuContent}>
      <section className={styles.hero}>
        <div className={styles.heroIcon}><Icon icon={BookOpenCheck} size={22} /></div>
        <span className={styles.heroOverline}>Экзаменационная подготовка</span>
        <h1>Тесты по анатомии</h1>
        <p>Проверенные ответы, пояснения по Гайворонскому, работа над ошибками и свободный просмотр уже отвеченных вопросов.</p>
        <div className={styles.metrics}>
          <div><strong>{total.toLocaleString("ru-RU")}</strong><span>вопросов</span></div>
          <div><strong>{parts.length}</strong><span>частей</span></div>
          <div><strong>100</strong><span>экзамен</span></div>
        </div>
      </section>

      {children}
      <PressableCard
        className={styles.flashCard}
        aria-label="Начать тренировку: флеш-тест на 50 случайных вопросов"
        onClick={() => !loading && onStart({ kind: "flash", title: "Тренировка · флеш-тест" })}
      >
        <span className={styles.flashIcon}><Icon icon={Shuffle} size={20} /></span>
        <div><strong>Тренировка · флеш-тест</strong><span>50 случайных вопросов со всего банка</span></div>
        <Icon icon={ChevronRight} size={18} />
      </PressableCard>
      <PressableCard
        className={styles.flashCard}
        aria-label="Начать экзамен на 100 случайных вопросов"
        onClick={() => !loading && onStart({ kind: "exam", title: "Экзамен" })}
      >
        <span className={styles.flashIcon}><Icon icon={BookOpenCheck} size={20} /></span>
        <div><strong>Экзамен</strong><span>100 случайных вопросов из всех частей · оценка от 2 до 5</span></div>
        <Icon icon={ChevronRight} size={18} />
      </PressableCard>

      <div className={styles.sectionHeading}>
        <div><h2>Выбери часть</h2><p>Прогресс считается отдельно за попытку</p></div>
        {loading && <span>Загрузка…</span>}
      </div>
      {error && <p className={styles.errorText}>{error}</p>}
      <div className={styles.partsList}>
        {parts.map((part) => (
          <PressableCard
            key={part.id}
            className={styles.partCard}
            onClick={() => !loading && onStart({ kind: "part", partId: part.id, title: part.title })}
          >
            <span className={styles.partNumber}>{part.id}</span>
            <div className={styles.partContent}>
              <strong>{part.title}</strong>
              <span>{part.topics}</span>
              <small>{part.questionCount} вопросов</small>
            </div>
            <Icon icon={ChevronRight} size={18} color="var(--ink-secondary)" />
          </PressableCard>
        ))}
      </div>
    </div>
  );
}
