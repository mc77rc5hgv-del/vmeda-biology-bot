import type { AnatomyExamAnswerResult, AnatomyExamPart, AnatomyExamQuestion, AnatomyRun } from "../types";
import { apiFetch } from "./client";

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
export async function startAnatomyRun(kind: AnatomyRun["kind"], partId?: number, rating = false): Promise<AnatomyRun> {
  return toRun(await apiFetch<AnatomyRunWire>("/api/v1/anatomy/exam/runs", {method: "POST", body: JSON.stringify({kind, part_id: partId, rating})}));
}
export async function activeAnatomyRun(): Promise<AnatomyRun | null> {
  const run = await apiFetch<AnatomyRunWire | null>("/api/v1/anatomy/exam/runs/active");
  return run ? toRun(run) : null;
}
export async function answerAnatomyRun(runId: string, position: number, selectedIndex: number): Promise<AnatomyExamAnswerResult> {
  const wire = await apiFetch<AnatomyExamAnswerWire>(`/api/v1/anatomy/exam/runs/${encodeURIComponent(runId)}/answer`, {method: "POST", body: JSON.stringify({position, selected_index: selectedIndex})});
  return toAnatomyAnswerResult(wire);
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
