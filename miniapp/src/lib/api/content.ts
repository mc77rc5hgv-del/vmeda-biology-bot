import { subjectMeta } from "../subjectRegistry";
import type { ContentSection, MaterialDetail, SearchResponse, SectionContents, SectionItemRef, SubjectDetail, SubjectSummary } from "../types";
import { absoluteApiUrl, apiFetch } from "./client";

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
      url: absoluteApiUrl(`/api/v1/materials/${encodeURIComponent(subjectId)}/${encodeURIComponent(sectionId)}/${encodeURIComponent(itemId)}/media/${index}`),
      caption: m.caption,
    })),
    quiz: wire.quiz,
  };
}
