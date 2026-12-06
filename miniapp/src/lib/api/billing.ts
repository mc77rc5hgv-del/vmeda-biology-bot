import { apiFetch } from "./client";

export interface SubscriptionPlan {
  id: number; title: string; short: string; price_stars: number; price_rub: number; card_transfer_url: string | null; duration_days: number | null;
  expires_at: string | null; benefits: string[]; badge: string | null; ai_limit: number | null;
  ai_period: string | null; subjects?: string[]; courses: number[]; unavailable_reason: string | null;
  anatomy_tests?: boolean; featured?: boolean; upgrade_credit_rub?: number; upgrade_credit_stars?: number;
  subject_options: { id: string; title: string; unavailable_reason: string | null }[];
}
export interface SubscriptionCatalog {
  plans: SubscriptionPlan[]; sbp_available: boolean;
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
