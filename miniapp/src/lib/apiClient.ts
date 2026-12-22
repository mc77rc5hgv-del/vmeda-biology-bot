import { notifySubscriptionRequired } from "./subscriptions";
import { subjectMeta } from "./subjectRegistry";
// Тонкий слой поверх настоящего web_api (см. web_api/README.md в репозитории бота) — единственное
// место, которое знает про формат данных на проводе (snake_case, ровно как в web_api/schemas.py)
// и переводит его в app-типы из lib/types.ts. lib/api.ts (диспетчер, решающий mock vs реальный
// вызов) — единственный, кто это импортирует; компоненты про существование этого файла не знают.
import type {
  AccessStatus,
  AnatomyExamAnswerResult,
  AnatomyExamPart,
  AnatomyExamQuestion,
  AnatomyRun,
  AnatomyRunSummary,
  ContentSection,
  DashboardStats,
  HistologyCatalog,
  HistologyPracticalQuestion,
  HistologySpecimen,
  HistologySpecimenSummary,
  HistologyStats,
  MaterialDetail,
  LearningState,
  SectionContents,
  SearchResponse,
  SectionItemRef,
  SubjectDetail,
  SubjectSummary,
  UserProfile,
} from "./types";
import { clearStoredSessionToken, getStoredSessionToken, storeSessionToken } from "./session";
import { useAuthStore } from "./store";

function expireSession() {
  if (useAuthStore.getState().status === "blocked") return;
  clearStoredSessionToken();
  useAuthStore.getState().setFailed("Сессия истекла. Закрой приложение и открой его заново из бота.");
}

function handleAccessError(response: Response) {
  if (response.status === 403 && response.headers.get("X-VMEDA-Account-Blocked") === "1") {
    clearStoredSessionToken();
    useAuthStore.getState().setBlocked();
  } else if (response.status === 401) {
    expireSession();
  }
}

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

function absoluteApiUrl(path: string): string {
  return path.startsWith("http://") || path.startsWith("https://") ? path : `${API_BASE_URL}${path}`;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function deadlineFetch<T>(url: string, init: RequestInit | undefined, consume: (response: Response) => Promise<T>): Promise<T> {
  const controller = new AbortController();
  const forwardAbort = () => controller.abort();
  if (init?.signal?.aborted) controller.abort();
  init?.signal?.addEventListener("abort", forwardAbort, {once: true});
  const timer = window.setTimeout(() => controller.abort(), 90_000);
  try {
    const method = (init?.method ?? "GET").toUpperCase();
    // Login can issue another session for the same Telegram identity. Purchase calls are single-shot.
    const retryable = method === "GET" || method === "HEAD" ||
      (method === "POST" && url === `${API_BASE_URL}/api/v1/auth/telegram`);
    const retryDelays = retryable ? [400, 900, 1800, 3000, 3500, 3500, 3500, 3500, 3500] : [];
    for (const delay of retryDelays) {
      try {
        const response = await fetch(url, {...init, signal: controller.signal});
        if (![502, 503, 504].includes(response.status)) return consume(response);
        await response.body?.cancel();
      } catch (error) {
        if (!(error instanceof TypeError) || controller.signal.aborted) throw error;
      }
      await new Promise<void>(resolve => window.setTimeout(resolve, delay));
      controller.signal.throwIfAborted();
    }
    return await consume(await fetch(url, {...init, signal: controller.signal}));
  } catch (error) {
    if (init?.signal?.aborted) throw error;
    if (controller.signal.aborted) throw new ApiError(408, "Сервер не успел ответить. Проверь соединение. Если запрос касался оплаты, сначала проверь её историю.");
    throw error;
  } finally {
    window.clearTimeout(timer);
    init?.signal?.removeEventListener("abort", forwardAbort);
  }
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getStoredSessionToken();
  const headers = new Headers(init?.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init?.body) headers.set("Content-Type", "application/json");

  return deadlineFetch(`${API_BASE_URL}${path}`, {...init, headers}, async response => {
    if (!response.ok) {
      handleAccessError(response);
      notifySubscriptionRequired(response);
      let detail = response.statusText;
      try { const body = await response.json(); detail = body.detail ?? detail; } catch { /* non-JSON error */ }
      throw new ApiError(response.status, detail);
    }
    return response.json() as Promise<T>;
  });
}

/** Загружает защищённое медиа с тем же session-токеном, что и JSON API. */
export async function fetchAuthorizedBlob(url: string, signal?: AbortSignal): Promise<Blob> {
  const token = getStoredSessionToken();
  const headers = new Headers();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const blob = await deadlineFetch(url, {headers, signal}, async response => {
    if (!response.ok) {
      handleAccessError(response);
      notifySubscriptionRequired(response);
      throw new ApiError(response.status, response.statusText);
    }
    return response.blob();
  });
  const bytes = new Uint8Array(await blob.arrayBuffer());
  const signature = [137, 80, 78, 71, 13, 10, 26, 10];
  if (signature.every((value, index) => bytes[index] === value)) {
    // Some WebViews report load for a damaged PNG but display an empty rectangle.
    const view = new DataView(bytes.buffer);
    let position = 8;
    let ended = false;
    while (position + 12 <= bytes.length) {
      const length = view.getUint32(position);
      const end = position + 12 + length;
      if (end > bytes.length) throw new Error("Повреждённый PNG-файл");
      let crc = 0xffffffff;
      for (let index = position + 4; index < end - 4; index++) {
        crc = (crc >>> 8) ^ PNG_CRC_TABLE[(crc ^ bytes[index]) & 255];
      }
      if ((crc ^ 0xffffffff) >>> 0 !== view.getUint32(end - 4)) throw new Error("Повреждённый PNG-файл");
      ended = bytes[position + 4] === 73 && bytes[position + 5] === 69 && bytes[position + 6] === 78 && bytes[position + 7] === 68;
      position = end;
      if (ended) break;
    }
    if (!ended) throw new Error("Неполный PNG-файл");
  }
  return blob;
}

const PNG_CRC_TABLE = Uint32Array.from({ length: 256 }, (_, value) => {
  let crc = value;
  for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
  return crc >>> 0;
});

// ==================== аутентификация (ТЗ §5) ====================

interface TelegramAuthResponseWire {
  session_token: string;
  user_id: number;
  first_name: string | null;
  last_name: string | null;
  username: string | null;
  photo_url: string | null;
}

export interface AuthProfile {
  userId: number;
  firstName: string | null;
  lastName: string | null;
  username: string | null;
  photoUrl: string | null;
}

/** Единственное место, где сырая initData вообще куда-то отправляется — прямиком на backend для
 * проверки подписи (см. web_api/auth.py). Сохраняет session-токен для всех последующих запросов
 * и возвращает профиль, который Telegram только что подтвердил живым (см. schemas.py:
 * TelegramAuthResponse — эти поля свежее, чем всё, что успел записать бот при последнем /start). */
export async function authenticateWithTelegram(initData: string): Promise<AuthProfile> {
  const body: TelegramAuthResponseWire = await apiFetch("/api/v1/auth/telegram", {
    method: "POST",
    body: JSON.stringify({ init_data: initData }),
  });
  if (useAuthStore.getState().status !== "blocked") storeSessionToken(body.session_token);
  return {
    userId: body.user_id,
    firstName: body.first_name,
    lastName: body.last_name,
    username: body.username,
    photoUrl: body.photo_url,
  };
}

export function checkSessionAccess(signal: AbortSignal): Promise<{active: boolean}> {
  return apiFetch("/api/v1/auth/session", {signal});
}

export function hasStoredSession(): boolean {
  return getStoredSessionToken() !== null;
}

// ==================== /me ====================

interface MeResponseWire {
  user_id: number;
  first_name: string | null;
  username: string | null;
  referral_count: number;
  referral_count_this_month: number;
  has_free_access: boolean;
  has_active_subscription: boolean;
  subscription_tier_title: string | null;
  is_admin: boolean;
}

export interface RealMe {
  userId: number;
  firstName: string | null;
  username: string | null;
  referralCount: number;
  referralCountThisMonth: number;
  hasFreeAccess: boolean;
  hasActiveSubscription: boolean;
  subscriptionTierTitle: string | null;
  isAdmin: boolean;
}

export async function fetchRealMe(): Promise<RealMe> {
  const body: MeResponseWire = await apiFetch("/api/v1/me");
  return {
    userId: body.user_id,
    firstName: body.first_name,
    username: body.username,
    referralCount: body.referral_count,
    referralCountThisMonth: body.referral_count_this_month,
    hasFreeAccess: body.has_free_access,
    hasActiveSubscription: body.has_active_subscription,
    subscriptionTierTitle: body.subscription_tier_title,
    isAdmin: body.is_admin,
  };
}

interface DashboardStatsWire {
  streak_days: number;
  xp: number;
  readiness_percent: number;
  daily_goal_minutes: number;
  minutes_left_today: number;
  studied_today?: boolean;
}

export async function fetchRealDashboard(): Promise<DashboardStats> {
  const body: DashboardStatsWire = await apiFetch("/api/v1/learning/dashboard");
  return {
    streakDays: body.streak_days,
    xp: body.xp,
    readinessPercent: body.readiness_percent,
    dailyGoalMinutes: body.daily_goal_minutes,
    minutesLeftToday: body.minutes_left_today,
    studiedToday: body.studied_today,
  };
}

// ==================== подписка и доступ ====================

interface AccessStatusWire {
  tester_access?: boolean;
  promo_access?: boolean;
  subscription_required?: boolean;
  maintenance?: boolean;
  can_open_anatomy_tests?: boolean;
  trial_available?: boolean;
  trial_expires_at?: string | null;
  trial_duration_hours?: number | null;
  can_open_subject: boolean;
  can_download: boolean;
  can_use_ai: boolean;
  ai_requests_left: number | null;
  subscription_expires_at: string | null;
  subscription_title: string | null;
  locked_reason: string | null;
}

function toAccessStatus(wire: AccessStatusWire): AccessStatus {
  return {
    testerAccess: wire.tester_access ?? false,
    promoAccess: wire.promo_access ?? false,
    subscriptionRequired: wire.subscription_required ?? false,
    maintenance: wire.maintenance ?? false,
    canOpenAnatomyTests: wire.can_open_anatomy_tests ?? false,
    canOpenSubject: wire.can_open_subject,
    trialAvailable: wire.trial_available ?? false,
    trialExpiresAt: wire.trial_expires_at ?? null,
    trialDurationHours: wire.trial_duration_hours ?? null,
    canDownload: wire.can_download,
    canUseAi: wire.can_use_ai,
    aiRequestsLeft: wire.ai_requests_left,
    subscriptionExpiresAt: wire.subscription_expires_at,
    subscriptionTitle: wire.subscription_title,
    lockedReason: wire.locked_reason,
  };
}

export async function fetchRealAccessStatus(subjectId: string): Promise<AccessStatus> {
  return toAccessStatus(await apiFetch(`/api/v1/access/${encodeURIComponent(subjectId)}`));
}

export async function enterSubject(subjectId: string): Promise<AccessStatus> {
  const result = await apiFetch<{access: AccessStatusWire}>(`/api/v1/access/${encodeURIComponent(subjectId)}/enter`, {method: "POST"});
  return toAccessStatus(result.access);
}

export interface StudySample {
  question: string;
  options: string[];
  correct: number;
  explanation: string;
  image_url?: string;
}

interface StudyOffer { id: number; price_rub: number; price_stars?: number }

interface StudyPreviewData {
  anatomy: StudySample[];
  histology: StudySample & { image_url: string };
  bundle: StudyOffer;
  test_pass: StudyOffer;
}

export async function fetchStudyPreview(): Promise<StudyPreviewData> {
  const data = await apiFetch<StudyPreviewData>("/api/v1/study-preview");
  return {...data, histology: {...data.histology, image_url: absoluteApiUrl(data.histology.image_url)}};
}

interface AnatomyRunAnswerWire extends AnatomyExamAnswerWire {
  position: number;
  question_num: number;
  chosen: string;
  selected_index: number;
}
type AnatomyRunWire = Omit<AnatomyRun, "questions" | "answers"> & {
  questions: AnatomyExamQuestionWire[];
  answers: AnatomyRunAnswerWire[];
};
function toAnatomyAnswerResult(wire: AnatomyExamAnswerWire): AnatomyExamAnswerResult {
  return {
    correct: wire.correct,
    correctIndex: wire.correct_index,
    correctLetter: wire.correct_letter,
    correctText: wire.correct_text,
    explanation: wire.explanation,
    wrongExplanation: wire.wrong_explanation ?? "",
    correctExplanation: wire.correct_explanation ?? wire.explanation,
    sourceWarning: wire.source_warning ?? "",
  };
}
function toRun(run: AnatomyRunWire): AnatomyRun {
  return {
    ...run,
    questions: run.questions.map(toAnatomyExamQuestion),
    answers: run.answers.map((saved) => ({
      ...toAnatomyAnswerResult(saved),
      position: saved.position,
      questionNum: saved.question_num,
      chosen: saved.chosen,
      selectedIndex: saved.selected_index,
    })),
  };
}
export async function startAnatomyRun(kind: AnatomyRun["kind"], partId?: number, rating = false, fromRunId?: string): Promise<AnatomyRun> {
  return toRun(await apiFetch<AnatomyRunWire>("/api/v1/anatomy/exam/runs", {method: "POST", body: JSON.stringify({kind, part_id: partId, rating, from_run_id: fromRunId})}));
}
export async function activeAnatomyRun(): Promise<AnatomyRun | null> {
  const run = await apiFetch<AnatomyRunWire | null>("/api/v1/anatomy/exam/runs/active");
  return run ? toRun(run) : null;
}
export function fetchUnfinishedAnatomyRuns(): Promise<AnatomyRunSummary[]> {
  return apiFetch("/api/v1/anatomy/exam/runs/unfinished");
}
export async function fetchAnatomyRun(runId: string): Promise<AnatomyRun> {
  return toRun(await apiFetch<AnatomyRunWire>(`/api/v1/anatomy/exam/runs/${encodeURIComponent(runId)}`));
}
export async function answerAnatomyRun(runId: string, position: number, selectedIndex: number): Promise<AnatomyExamAnswerResult> {
  const wire = await apiFetch<AnatomyExamAnswerWire>(`/api/v1/anatomy/exam/runs/${encodeURIComponent(runId)}/answer`, {method: "POST", body: JSON.stringify({position, selected_index: selectedIndex})});
  return toAnatomyAnswerResult(wire);
}

export async function finishAnatomyRun(runId: string): Promise<AnatomyRun> {
  return toRun(await apiFetch<AnatomyRunWire>(`/api/v1/anatomy/exam/runs/${encodeURIComponent(runId)}/finish`, {method: "POST"}));
}

export function fetchAnatomyPreferences(): Promise<{rating: boolean}> {
  return apiFetch("/api/v1/anatomy/exam/preferences");
}
export function setAnatomyPreferences(rating: boolean): Promise<{rating: boolean}> {
  return apiFetch("/api/v1/anatomy/exam/preferences", {method: "POST", body: JSON.stringify({rating})});
}
export interface AnatomyRatings {
  own_rank: number | null;
  entries: {rank: number; name: string; correct?: number; total?: number; best_correct?: number; best_total?: number; attempts: number}[];
}
export function fetchAnatomyRatings(kind: "part" | "flash"): Promise<AnatomyRatings> {
  return apiFetch(`/api/v1/anatomy/exam/ratings/${kind}`);
}

export async function fetchRealSubscriptionSummary(): Promise<AccessStatus> {
  return toAccessStatus(await apiFetch("/api/v1/subscription"));
}

/** Собирает UserProfile (app-тип, см. lib/types.ts) из ДВУХ источников — см. schemas.py на
 * бэкенде за тем, почему они не слиты в один ответ: authProfile (из initData, всегда самый
 * свежий first_name/username/фото) и /me (referral_count и т.п., которых в initData нет вообще).
 * firstName/username предпочитают authProfile — /me их читает из stats.json, где может быть
 * пусто у пользователя, которого бот никогда не видел, хотя Telegram явно назвал его имя прямо
 * сейчас. */
export function mergeProfile(authProfile: AuthProfile, me: RealMe): UserProfile {
  return {
    id: me.userId,
    firstName: authProfile.firstName ?? me.firstName ?? "Студент",
    lastName: authProfile.lastName,
    username: authProfile.username ?? me.username,
    photoUrl: authProfile.photoUrl,
    referralCount: me.referralCount,
    referralCountThisMonth: me.referralCountThisMonth,
  };
}

// ==================== контент (только реально подключённые предметы) ====================
// См. web_api/routers/subjects.py на бэкенде. Для неподключённого subject_id вернётся 404 --
// lib/api.ts сам решает (флаг realBacked в subjectRegistry.ts), для кого вообще пробовать эти
// вызовы, здесь только чистая передача.

interface SubjectSummaryWire {
  id: string;
  title: string;
  emoji: string;
  description: string | null;
  course: 1 | 2;
  has_ai: boolean;
  maintenance?: boolean;
  maintenance_reason?: string | null;
  total_items?: number | null;
}

interface SubjectDetailWire extends SubjectSummaryWire {
  sections: Array<{ id: string; title: string; item_count: number; kind: "flat" | "grouped" }>;
}

function toSubjectSummary(wire: SubjectSummaryWire): SubjectSummary {
  return {
    id: wire.id,
    title: wire.title,
    accent: subjectMeta(wire.id)?.accent ?? "biochemistry",
    // Метка только когда она что-то сообщает: «VMEDA AI»/«Курс» стояли почти на каждой карточке.
    tag: wire.maintenance ? "Техобслуживание" : "",
    course: wire.course,
    readiness: null, // прогресс/готовность для реальных предметов ещё не подключены (см. README web_api)
    locked: wire.maintenance ?? false,
    hasAi: wire.has_ai,
    lockedReason: wire.maintenance_reason ?? undefined,
    totalItems: wire.total_items ?? null,
  };
}

interface SearchResponseWire {
  results: Array<{ subject_id: string; subject_title: string; section_id: string; section_title: string; item_id: string; title: string }>;
  has_more: boolean;
}

export async function searchRealMaterials(query: string, signal?: AbortSignal): Promise<SearchResponse> {
  const body: SearchResponseWire = await apiFetch(`/api/v1/search?q=${encodeURIComponent(query)}`, { signal });
  return {
    results: body.results.map((item) => ({
      subjectId: item.subject_id,
      subjectTitle: item.subject_title,
      sectionId: item.section_id,
      sectionTitle: item.section_title,
      itemId: item.item_id,
      title: item.title,
    })),
    hasMore: body.has_more,
  };
}

export async function fetchRealSubjects(): Promise<SubjectSummary[]> {
  const wire: SubjectSummaryWire[] = await apiFetch("/api/v1/subjects");
  return wire.map(toSubjectSummary);
}

export interface BiochemistryCreditQuestion {
  number: number;
  title: string;
  short_title: string;
}

export interface BiochemistryCreditCatalog {
  question_count: number;
  topics: { id: number; title: string; questions: BiochemistryCreditQuestion[] }[];
}

export interface BiochemistryCreditAnswer extends BiochemistryCreditQuestion {
  topic: number;
  paragraphs: string[];
  diagrams: { caption: string; width: number; height: number; url: string }[];
}

export interface BiochemistryTicketItem {
  position: number;
  answer_number: number | null;
  note?: string;
  alternatives?: number[];
  wording?: string;
}

export interface BiochemistryTicket {
  number: number;
  status: "confirmed" | "unverified";
  items: BiochemistryTicketItem[];
}

export interface BiochemistryTicketCatalog {
  ticket_count: number;
  source_note: string;
  tickets: BiochemistryTicket[];
}

const BIOCHEMISTRY_CREDIT = "/api/v1/subjects/biochemistry/credit/questions";
const BIOCHEMISTRY_TICKETS = "/api/v1/subjects/biochemistry/credit/tickets";

export function fetchBiochemistryTickets(signal: AbortSignal): Promise<BiochemistryTicketCatalog> {
  return apiFetch(BIOCHEMISTRY_TICKETS, { signal });
}

export function fetchBiochemistryCredit(signal: AbortSignal): Promise<BiochemistryCreditCatalog> {
  return apiFetch(BIOCHEMISTRY_CREDIT, { signal });
}

export async function fetchBiochemistryCreditAnswer(number: number, signal: AbortSignal): Promise<BiochemistryCreditAnswer> {
  const answer = await apiFetch<BiochemistryCreditAnswer>(`${BIOCHEMISTRY_CREDIT}/${number}`, { signal });
  return { ...answer, diagrams: answer.diagrams.map((diagram) => ({ ...diagram, url: absoluteApiUrl(diagram.url) })) };
}

export async function fetchRealSubjectDetail(subjectId: string): Promise<SubjectDetail> {
  const wire: SubjectDetailWire = await apiFetch(`/api/v1/subjects/${encodeURIComponent(subjectId)}`);
  const sections: ContentSection[] = wire.sections.map((s) => ({
    id: s.id,
    title: s.title,
    itemCount: s.item_count,
    kind: s.kind,
  }));
  return { ...toSubjectSummary(wire), sections };
}

type SectionContentsWire =
  | { id: string; title: string; kind: "flat"; items: Array<{ id: string; title: string; order: number; total: number }> }
  | {
      id: string;
      title: string;
      kind: "grouped";
      // locked/locked_reason присутствуют только у Анатомии (см. web_api/routers/subjects.py::
      // _annotate_anatomy_groups) -- у остальных группированных разделов их нет вообще.
      groups: Array<{ id: string; title: string; item_count: number; locked?: boolean; locked_reason?: string | null }>;
    };

export async function fetchRealSection(subjectId: string, sectionId: string): Promise<SectionContents> {
  const wire: SectionContentsWire = await apiFetch(
    `/api/v1/subjects/${encodeURIComponent(subjectId)}/sections/${encodeURIComponent(sectionId)}`
  );
  if (wire.kind === "grouped") {
    return {
      kind: "grouped",
      groups: wire.groups.map((g) => ({
        id: g.id,
        title: g.title,
        itemCount: g.item_count,
        locked: g.locked,
        lockedReason: g.locked_reason,
      })),
    };
  }
  return {
    kind: "flat",
    items: wire.items.map((i) => ({ id: i.id, title: i.title, order: i.order, total: i.total })),
  };
}

interface GroupDetail {
  id: string;
  title: string;
  parentId?: string | null;
  subgroups?: { id: string; title: string; item_count: number }[];
  sections?: { title: string; items: SectionItemRef[] }[];
  items: SectionItemRef[];
}

export async function fetchRealGroup(subjectId: string, sectionId: string, groupId: string): Promise<GroupDetail> {
  return apiFetch(
    `/api/v1/subjects/${encodeURIComponent(subjectId)}/sections/${encodeURIComponent(sectionId)}/groups/${encodeURIComponent(groupId)}`
  );
}

interface MaterialWire {
  id: string;
  title: string;
  content_html: string;
  sources: string[];
  order: number;
  total: number;
  group_id: string | null;
  prev_id: string | null;
  next_id: string | null;
  media: Array<{ path: string; caption: string }>;
  quiz: { options: string[] } | null;
}

interface QuizAnswerResponseWire {
  correct: boolean;
  correct_index: number;
}

export interface QuizAnswerResult {
  correct: boolean;
  correctIndex: number;
}

/** correct_index раскрывается только этим запросом, ПОСЛЕ того как пользователь уже выбрал
 * вариант -- см. web_api/content.py::check_quiz_answer и docstring MaterialDetail.quiz. */
export async function checkQuizAnswer(
  subjectId: string,
  sectionId: string,
  itemId: string,
  selectedIndex: number,
  attemptId: string = crypto.randomUUID()
): Promise<QuizAnswerResult> {
  const wire: QuizAnswerResponseWire = await apiFetch(
    `/api/v1/materials/${encodeURIComponent(subjectId)}/${encodeURIComponent(sectionId)}/${encodeURIComponent(itemId)}/answer`,
    { method: "POST", body: JSON.stringify({ selected_index: selectedIndex, attempt_id: attemptId }) }
  );
  return { correct: wire.correct, correctIndex: wire.correct_index };
}

// ==================== экзаменационный тест по анатомии ====================

interface AnatomyExamPartWire {
  id: number;
  title: string;
  topics: string;
  question_count: number;
}

interface AnatomyExamQuestionWire {
  id: string;
  num: number;
  question: string;
  option_letters: string[];
  options: string[];
}

interface AnatomyExamAnswerWire {
  correct: boolean;
  correct_index: number;
  correct_letter: string;
  correct_text: string;
  explanation: string;
  wrong_explanation?: string;
  correct_explanation?: string;
  source_warning?: string;
}

function toAnatomyExamQuestion(wire: AnatomyExamQuestionWire): AnatomyExamQuestion {
  return {
    id: wire.id,
    num: wire.num,
    question: wire.question,
    optionLetters: wire.option_letters,
    options: wire.options,
  };
}

export async function fetchAnatomyExamParts(): Promise<AnatomyExamPart[]> {
  const wire = await apiFetch<AnatomyExamPartWire[]>("/api/v1/anatomy/exam/parts");
  return wire.map((part) => ({
    id: part.id,
    title: part.title,
    topics: part.topics,
    questionCount: part.question_count,
  }));
}

export async function fetchAnatomyExamPartQuestions(partId: number): Promise<AnatomyExamQuestion[]> {
  const wire = await apiFetch<AnatomyExamQuestionWire[]>(`/api/v1/anatomy/exam/parts/${partId}/questions`);
  return wire.map(toAnatomyExamQuestion);
}

export async function fetchAnatomyExamFlashQuestions(): Promise<AnatomyExamQuestion[]> {
  const wire = await apiFetch<AnatomyExamQuestionWire[]>("/api/v1/anatomy/exam/flash?limit=50");
  return wire.map(toAnatomyExamQuestion);
}

export async function checkAnatomyExamAnswer(
  questionNum: number,
  selectedIndex: number,
): Promise<AnatomyExamAnswerResult> {
  const wire = await apiFetch<AnatomyExamAnswerWire>(
    `/api/v1/anatomy/exam/questions/${questionNum}/answer`,
    { method: "POST", body: JSON.stringify({ selected_index: selectedIndex }) },
  );
  return {
    correct: wire.correct,
    correctIndex: wire.correct_index,
    correctLetter: wire.correct_letter,
    correctText: wire.correct_text,
    explanation: wire.explanation,
    wrongExplanation: wire.wrong_explanation ?? "",
    correctExplanation: wire.correct_explanation ?? wire.explanation,
    sourceWarning: wire.source_warning ?? "",
  };
}

// ==================== гистология · ЭКЗАМЕН ====================

interface HistologySpecimenWire {
  id: string;
  number: number;
  title: string;
  stain: string | null;
  magnification: string | null;
  group_id: string;
  group_title: string;
  image_count: number;
  practical_available: boolean;
}

interface HistologyStatsWire {
  total_specimens: number;
  attempts: number;
  known: number;
  wrong: number;
  accuracy_percent: number;
  mastered_specimens: number;
  active_mistakes: number;
  mistake_ids: string[];
}

function toHistologySummary(wire: HistologySpecimenWire): HistologySpecimenSummary {
  return {
    id: wire.id,
    number: wire.number,
    title: wire.title,
    stain: wire.stain,
    magnification: wire.magnification,
    groupId: wire.group_id,
    groupTitle: wire.group_title,
    imageCount: wire.image_count,
    practicalAvailable: wire.practical_available,
  };
}

function toHistologyStats(wire: HistologyStatsWire): HistologyStats {
  return {
    totalSpecimens: wire.total_specimens,
    attempts: wire.attempts,
    known: wire.known,
    wrong: wire.wrong,
    accuracy: wire.accuracy_percent,
    mastered: wire.mastered_specimens,
    activeMistakes: wire.active_mistakes,
    mistakeIds: wire.mistake_ids,
  };
}

export type HistologyCatalogScope = "exam" | "diagnostics";

export async function fetchHistologyCatalog(scope: HistologyCatalogScope = "exam"): Promise<HistologyCatalog> {
  const wire = await apiFetch<{
    title: string;
    total_specimens: number;
    groups: Array<{ id: string; title: string; menu_title: string; specimens: HistologySpecimenWire[] }>;
  }>(`/api/v1/histology/exam/catalog?scope=${scope}`);
  return {
    title: wire.title,
    totalSpecimens: wire.total_specimens,
    groups: wire.groups.map((group) => ({
      id: group.id,
      title: group.title,
      menuTitle: group.menu_title,
      specimens: group.specimens.map(toHistologySummary),
    })),
  };
}

export async function fetchHistologyStats(): Promise<HistologyStats> {
  return toHistologyStats(await apiFetch<HistologyStatsWire>("/api/v1/histology/exam/stats"));
}

export async function fetchHistologySpecimen(specimenId: string, scope: HistologyCatalogScope): Promise<HistologySpecimen> {
  const wire = await apiFetch<HistologySpecimenWire & {
    protocol: string;
    practical_protocol?: HistologySpecimen["practicalProtocol"];
    images: string[];
    image_guides?: Array<Omit<HistologySpecimen["imageGuides"][number], "examCaption"> & { exam_caption?: string }>;
    metadata_note?: string;
    sources?: HistologySpecimen["sources"];
    markers: Array<{ x: number; y: number; label: string }>;
  }>(`/api/v1/histology/exam/specimens/${encodeURIComponent(specimenId)}?scope=${scope}`);
  return {
    ...toHistologySummary(wire),
    protocol: wire.protocol,
    practicalProtocol: wire.practical_protocol,
    images: wire.images.map(absoluteApiUrl),
    imageGuides: (wire.image_guides ?? []).map(({ exam_caption, ...guide }) => ({ ...guide, examCaption: exam_caption })),
    metadataNote: wire.metadata_note ?? "",
    sources: wire.sources ?? [],
    markers: wire.markers,
  };
}

export async function fetchHistologyPractical(
  scope = "all",
  limit = 10,
  catalogScope: HistologyCatalogScope = "exam",
): Promise<HistologyPracticalQuestion[]> {
  const params = new URLSearchParams({ scope, limit: String(limit), photo_variants: "true" });
  if (catalogScope === "diagnostics") params.set("catalog_scope", catalogScope);
  const wire = await apiFetch<Array<{ id: string; position: number; image_url: string; attempt_id: string; photo_id?: string }>>(
    `/api/v1/histology/exam/practical?${params}`,
  );
  return wire.map((item) => ({
    id: item.id,
    position: item.position,
    imageUrl: absoluteApiUrl(item.image_url),
    attemptId: item.attempt_id,
    photoId: item.photo_id,
  }));
}

export async function revealHistologyAnswer(
  specimenId: string,
  photoId?: string,
  catalogScope: HistologyCatalogScope = "exam",
): Promise<HistologySpecimenSummary & { protocol: string; guessImageNote: string }> {
  const params = new URLSearchParams();
  if (photoId) params.set("photo_id", photoId);
  if (catalogScope === "diagnostics") params.set("catalog_scope", catalogScope);
  const query = params.size ? `?${params}` : "";
  const wire = await apiFetch<HistologySpecimenWire & { protocol: string; guess_image_note?: string }>(
    `/api/v1/histology/exam/specimens/${encodeURIComponent(specimenId)}/reveal${query}`,
    { method: "POST" },
  );
  return { ...toHistologySummary(wire), protocol: wire.protocol, guessImageNote: wire.guess_image_note ?? "" };
}

export async function gradeHistologyAnswer(
  specimenId: string,
  known: boolean,
  scope: string,
  attemptId: string,
): Promise<HistologyStats> {
  const wire = await apiFetch<HistologyStatsWire>(
    `/api/v1/histology/exam/specimens/${encodeURIComponent(specimenId)}/grade`,
    { method: "POST", body: JSON.stringify({ known, scope, attempt_id: attemptId }) },
  );
  return toHistologyStats(wire);
}

// ==================== VMedA AI ====================
// Единственный роутер web_api, который реально вызывает AI-пайплайн бота (см.
// web_api/routers/ai.py) -- всё остальное здесь только отдаёт уже готовый контент.

interface AiSolveResponseWire {
  answer_html: string;
  low_confidence: boolean;
  confidence_note: string | null;
  requests_left: number | null;
  session_active: boolean;
}

export interface AiSolveResult {
  answerHtml: string;
  lowConfidence: boolean;
  confidenceNote: string | null;
  requestsLeft: number | null;
  sessionActive: boolean;
}

export interface AiSolveInput {
  subjectId?: string;
  mode: "text" | "photo";
  text?: string;
  imageBase64?: string;
}

export async function solveAiTask(input: AiSolveInput): Promise<AiSolveResult> {
  const wire: AiSolveResponseWire = await apiFetch("/api/v1/ai/solve", {
    method: "POST",
    body: JSON.stringify({
      subject_id: input.subjectId,
      mode: input.mode,
      text: input.text,
      image_base64: input.imageBase64,
    }),
  });
  return {
    answerHtml: wire.answer_html,
    lowConfidence: wire.low_confidence,
    confidenceNote: wire.confidence_note,
    requestsLeft: wire.requests_left,
    sessionActive: wire.session_active,
  };
}

export async function fetchRealMaterial(
  subjectId: string,
  sectionId: string,
  itemId: string
): Promise<MaterialDetail> {
  const wire: MaterialWire = await apiFetch(
    `/api/v1/materials/${encodeURIComponent(subjectId)}/${encodeURIComponent(sectionId)}/${encodeURIComponent(itemId)}`
  );
  return {
    id: wire.id,
    subjectId,
    sectionId,
    title: wire.title,
    order: wire.order,
    totalInSection: wire.total,
    groupId: wire.group_id,
    prevId: wire.prev_id,
    nextId: wire.next_id,
    blocks: [],
    rawHtml: wire.content_html,
    sources: wire.sources,
    media: wire.media.map((m, index) => ({
      url: `${API_BASE_URL}/api/v1/materials/${encodeURIComponent(subjectId)}/${encodeURIComponent(sectionId)}/${encodeURIComponent(itemId)}/media/${index}`,
      caption: m.caption,
    })),
    quiz: wire.quiz,
  };
}

interface LearningMaterialWire {
  subject_id: string;
  section_id: string;
  material_id: string;
  subject_title: string;
  section_title: string;
  material_title: string;
  material_order: number;
  total_in_section: number;
  last_opened_at: string;
}

interface LearningStateWire {
  completed_keys: string[];
  favorites: LearningMaterialWire[];
  last_material: LearningMaterialWire | null;
  last_step?: {path: string; updated_at: string} | null;
  completed_by_subject: Record<string, number>;
  completed_total: number;
  quiz_attempts: number;
  quiz_correct: number;
}

function toLearningMaterial(wire: LearningMaterialWire) {
  return {
    subjectId: wire.subject_id,
    sectionId: wire.section_id,
    materialId: wire.material_id,
    subjectTitle: wire.subject_title,
    sectionTitle: wire.section_title,
    materialTitle: wire.material_title,
    materialOrder: wire.material_order,
    totalInSection: wire.total_in_section,
    lastOpenedAt: wire.last_opened_at,
  };
}

function toLearningState(wire: LearningStateWire): LearningState {
  return {
    lastStep: wire.last_step ? {path: wire.last_step.path, updatedAt: wire.last_step.updated_at} : null,
    completedKeys: wire.completed_keys,
    favorites: wire.favorites.map(toLearningMaterial),
    lastMaterial: wire.last_material ? toLearningMaterial(wire.last_material) : null,
    completedBySubject: wire.completed_by_subject,
    completedTotal: wire.completed_total,
    quizAttempts: wire.quiz_attempts,
    quizCorrect: wire.quiz_correct,
  };
}

export async function fetchLearningState(): Promise<LearningState> {
  return toLearningState(await apiFetch<LearningStateWire>("/api/v1/learning/state"));
}

export interface MaterialTouchInput {
  subjectId: string;
  sectionId: string;
  materialId: string;
  subjectTitle?: string;
  sectionTitle?: string;
  materialTitle: string;
  materialOrder: number;
  totalInSection: number;
}

export async function touchLearningMaterial(input: MaterialTouchInput): Promise<LearningState> {
  return toLearningState(await apiFetch<LearningStateWire>("/api/v1/learning/materials/touch", {
    method: "POST",
    body: JSON.stringify({
      subject_id: input.subjectId,
      section_id: input.sectionId,
      material_id: input.materialId,
      subject_title: input.subjectTitle ?? "",
      section_title: input.sectionTitle ?? "",
      material_title: input.materialTitle,
      material_order: input.materialOrder,
      total_in_section: input.totalInSection,
    }),
  }));
}

export async function setLearningFlag(
  input: Pick<MaterialTouchInput, "subjectId" | "sectionId" | "materialId">,
  flag: "completed" | "favorite",
  value: boolean,
): Promise<LearningState> {
  const path = [input.subjectId, input.sectionId, input.materialId].map(encodeURIComponent).join("/");
  return toLearningState(await apiFetch<LearningStateWire>(`/api/v1/learning/materials/${path}/${flag}`, {
    method: "POST",
    body: JSON.stringify({ value }),
  }));
}

export interface SubscriptionPlan {
  id: number; title: string; short: string; price_stars: number; price_rub: number; card_transfer_url: string | null; duration_days: number | null;
  regular_price_rub?: number; regular_price_stars?: number;
  expires_at: string | null; benefits: string[]; badge: string | null; ai_limit: number | null;
  ai_period: string | null; subjects?: string[]; courses: number[]; unavailable_reason: string | null;
  anatomy_tests?: boolean; featured?: boolean; upgrade_credit_rub?: number; upgrade_credit_stars?: number;
  subject_options: { id: string; title: string; unavailable_reason: string | null }[];
}
export interface SubscriptionCatalog {
  plans: SubscriptionPlan[]; sbp_available: boolean; sale_until?: string | null; sale_percent?: number | null;
  current: { active: boolean; tier_id: number | null; title: string | null; expires_at: string | null;
    benefits: string[]; ai_remaining: number | null; ai_limit: number | null; ai_period: string | null;
    access: { id: string; title: string; available: boolean }[] };
}
export function fetchSubscriptionCatalog(): Promise<SubscriptionCatalog> {
  return apiFetch("/api/v1/subscriptions/catalog");
}
export function createSubscriptionInvoice(tierId: number, subject?: string): Promise<{url: string; payment_id: string}> {
  return apiFetch("/api/v1/subscriptions/invoice", {method: "POST", body: JSON.stringify({tier_id: tierId, subject})});
}
export function createSbpSubscription(tierId: number, price: number, requestKey: string, subject?: string): Promise<{url: string | null; payment_id: string; amount_minor: number}> {
  return apiFetch("/api/v1/subscriptions/sbp", {
    method: "POST",
    body: JSON.stringify({tier_id: tierId, expected_price: price, request_key: requestKey, subject}),
  });
}
export function fetchSubscriptionPayment(id: string): Promise<{status: "processing" | "applied" | "review" | "resolved_keep" | "failed" | "cancelled"}> {
  return apiFetch(`/api/v1/subscriptions/payments/${encodeURIComponent(id)}`);
}

export interface BillingPayment { id: string; tier_id: number; subject: string | null; amount_minor: number; created: number; state: string; reason: string | null; url: string | null }
export function fetchBillingHistory(): Promise<{payments: BillingPayment[]}> {
  return apiFetch("/api/v1/subscriptions/history");
}

let navigationQueue: Promise<unknown> = Promise.resolve();
export function saveLearningNavigation(path: string): Promise<{path: string; updated_at: string}> {
  const next = navigationQueue.catch(() => undefined).then(() => apiFetch<{path: string; updated_at: string}>("/api/v1/learning/navigation", {method: "POST", body: JSON.stringify({path})}));
  navigationQueue = next;
  return next;
}



export type HistologyTheorySection = {
  id: number;
  title: string;
  questions: { number: number; title: string }[];
};
export type HistologyTheoryAnswer = HistologyTheorySection["questions"][number] & {
  source_pages?: number[];
  paragraphs: { label: string; text: string; image?: string }[];
};

export function histologyTheorySourceUrl(number: number, page: number) {
  return absoluteApiUrl(`/api/v1/histology/exam/theory/${number}/source/${page}`);
}

export function histologyTheoryImageUrl(number: number, index: number) {
  return absoluteApiUrl(`/api/v1/histology/exam/theory/${number}/media/${index}`);
}
type HistologyTestSummary = { id: string; number: number; question: string; module_id: string };
export type HistologyTestQuestion = Omit<HistologyTestSummary, "module_id"> & { options: string[] };
export type HistologyTestAnswer = {
  correct: boolean | null;
  correct_option: number | null;
  source_correct_option: number;
  explanation: string;
};

export function fetchHistologyTheory() {
  return apiFetch<HistologyTheorySection[]>("/api/v1/histology/exam/theory");
}

export function fetchHistologyTheoryAnswer(number: string) {
  return apiFetch<HistologyTheoryAnswer>(`/api/v1/histology/exam/theory/${encodeURIComponent(number)}`);
}

export function fetchHistologyTestCatalog() {
  return apiFetch<{
    modules: { id: string; title: string; question_count: number }[];
    rules: {
      questions_per_attempt: number;
      thresholds: { grade: string; min_correct: number; max_correct: number }[];
    };
  }>("/api/v1/histology/exam/tests");
}

export function startHistologyTest(moduleId: string | null) {
  const query = moduleId ? `?module_id=${encodeURIComponent(moduleId)}` : "";
  return apiFetch<HistologyTestQuestion[]>(`/api/v1/histology/exam/tests/start${query}`, { method: "POST" });
}

export function fetchHistologyTestQuestion(id: string) {
  return apiFetch<HistologyTestQuestion>(`/api/v1/histology/exam/tests/${encodeURIComponent(id)}`);
}

export function answerHistologyTest(id: string, option: number) {
  return apiFetch<HistologyTestAnswer>(`/api/v1/histology/exam/tests/${encodeURIComponent(id)}/answer`, {
    method: "POST", body: JSON.stringify({ option }),
  });
}
