import { notifySubscriptionRequired } from "../subscriptions";
import { clearStoredSessionToken, getStoredSessionToken } from "../session";
import { useAuthStore } from "../store";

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

export function absoluteApiUrl(path: string): string {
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

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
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
