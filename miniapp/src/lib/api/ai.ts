import { apiFetch } from "./client";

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
