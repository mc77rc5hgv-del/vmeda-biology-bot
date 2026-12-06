import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import type { ExamScope } from "../components/ExamAccessGate";
import { saveLearningNavigation } from "../lib/api/learning";
import { useLastStepStore } from "../lib/lastStep";
import { useAuthStore } from "../lib/store";
import { paidSubjectTitles, subscriptionPath } from "../lib/subscriptions";

function examScopeForPath(pathname: string): ExamScope | undefined {
  if (/^\/tests\/anatomy\/?$/.test(pathname)) return "anatomy_tests";
  if (/^\/(?:histology|subjects\/histology|materials\/histology)(?:\/|$)/.test(pathname)) return "histology";
  if (/^\/(?:subjects|materials)\/anatomy(?:\/|$)/.test(pathname)) return "anatomy";
}

export function useAppNavigation() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const examScope = examScopeForPath(pathname);
  const subjectId = pathname.match(/^\/(?:subjects|materials|tests)\/([^/]+)/)?.[1]
    ?? (pathname.startsWith("/histology/") ? "histology" : undefined);
  useEffect(() => {
    const handle = (event: Event) => {
      const requestedSubject = (event as CustomEvent<{subjectId: string}>).detail?.subjectId;
      // Ignore late failures from requests belonging to a page already left.
      if (requestedSubject && Object.hasOwn(paidSubjectTitles, requestedSubject) &&
          (subjectId === requestedSubject || examScope === requestedSubject)) {
        if (examScope) {
          void queryClient.invalidateQueries({ queryKey: ["access", examScope] });
          return;
        }
        navigate(subscriptionPath(requestedSubject, pathname), {replace: true});
      }
    };
    window.addEventListener("vmeda:subscription-required", handle);
    return () => window.removeEventListener("vmeda:subscription-required", handle);
  }, [pathname, navigate, subjectId, examScope, queryClient]);
  const owner = useAuthStore((state) => String(state.profile?.userId ?? "preview"));
  const remember = useLastStepStore((state) => state.remember);
  useEffect(() => {
    remember(owner, pathname);
    const step = useLastStepStore.getState().steps[owner];
    if (owner !== "preview" && step?.path === pathname) {
      void saveLearningNavigation(pathname).then(() => {
        void queryClient.invalidateQueries({queryKey: ["learning"]});
      }).catch(() => { /* local dated bookmark remains on network failure */ });
    }
  }, [owner, pathname, remember, queryClient]);
  return { subjectId, examScope };
}
