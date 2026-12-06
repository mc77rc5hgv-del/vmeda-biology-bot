import { useEffect } from "react";
import { AppRoutes } from "./app/AppRoutes";
import { useAppNavigation } from "./app/useAppNavigation";
import { BottomNav } from "./components/BottomNav";
import { ExamAccessGate } from "./components/ExamAccessGate";
import { SubjectTheme } from "./components/SubjectTheme";
import { applyPreferredTheme } from "./lib/theme";

export function App() {
  const { subjectId, examScope } = useAppNavigation();
  useEffect(() => { applyPreferredTheme(); }, [subjectId]);

  return (
    <SubjectTheme subjectId={subjectId} appShell>
      <ExamAccessGate scope={examScope}>
        <AppRoutes />
      </ExamAccessGate>
      <BottomNav />
    </SubjectTheme>
  );
}
