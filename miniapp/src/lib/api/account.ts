import { getStoredSessionToken, storeSessionToken } from "../session";
import { useAuthStore } from "../store";
import type { AccessStatus, DashboardStats, UserProfile } from "../types";
import { absoluteApiUrl, apiFetch } from "./client";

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
