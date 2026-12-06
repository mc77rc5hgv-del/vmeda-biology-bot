import type { HistologyCatalog, HistologyPracticalQuestion, HistologySpecimen, HistologySpecimenSummary, HistologyStats } from "../types";
import { absoluteApiUrl, apiFetch } from "./client";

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
    images: string[];
    image_guides?: Array<Omit<HistologySpecimen["imageGuides"][number], "examCaption"> & { exam_caption?: string }>;
    metadata_note?: string;
    sources?: HistologySpecimen["sources"];
    markers: Array<{ x: number; y: number; label: string }>;
  }>(`/api/v1/histology/exam/specimens/${encodeURIComponent(specimenId)}?scope=${scope}`);
  return {
    ...toHistologySummary(wire),
    protocol: wire.protocol,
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

export type HistologyTheorySection = {
  id: number;
  title: string;
  questions: { number: number; title: string }[];
};
export type HistologyTheoryAnswer = HistologyTheorySection["questions"][number] & {
  paragraphs: { label: string; text: string }[];
};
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
