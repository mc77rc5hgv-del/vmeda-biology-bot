import { Route, Routes } from "react-router-dom";
import { HomePage } from "../pages/Home";
import { SubjectPage } from "../pages/Subject";
import { SectionPage } from "../pages/Section";
import { GroupPage } from "../pages/Group";
import { MaterialPage } from "../pages/Material";
import { TestPage } from "../pages/Test";
import { AiPage } from "../pages/Ai";
import { SubscriptionsPage } from "../pages/Subscriptions";
import { ProfilePage } from "../pages/Profile";
import { ReferralPage } from "../pages/Referral";
import { FavoritesPage } from "../pages/Favorites";
import { ProgressPage } from "../pages/Progress";
import { SearchPage } from "../pages/Search";
import { NotFoundPage } from "../pages/NotFound";
import { HistologyCatalogPage, HistologyExamPage, HistologyGuessPage } from "../pages/HistologyExam";
import { HistologyTestPage, HistologyTheoryPage } from "../pages/HistologyStudy";
import { HistologySpecimenPage } from "../pages/HistologySpecimen";

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<HomePage />} />
      <Route path="/subjects/:subjectId" element={<SubjectPage />} />
      <Route path="/subjects/:subjectId/sections/:sectionId" element={<SectionPage />} />
      <Route path="/subjects/:subjectId/sections/:sectionId/groups/:groupId" element={<GroupPage />} />
      <Route path="/materials/:subjectId/:sectionId/:materialId" element={<MaterialPage />} />
      <Route path="/tests/:subjectId" element={<TestPage />} />
      <Route path="/search" element={<SearchPage />} />
      <Route path="/histology/exam" element={<HistologyExamPage />} />
      <Route path="/histology/exam/specimens" element={<HistologyCatalogPage key="exam" />} />
      <Route path="/histology/exam/tests/:questionId?" element={<HistologyTestPage />} />
      <Route path="/histology/exam/theory/:number?" element={<HistologyTheoryPage />} />
      <Route path="/histology/exam/guess" element={<HistologyGuessPage />} />
      <Route path="/histology/diagnostics" element={<HistologyCatalogPage key="diagnostics" diagnostics />} />
      <Route path="/histology/diagnostics/:diagnosticId/guess" element={<HistologyGuessPage />} />
      <Route path="/histology/specimens/:specimenId" element={<HistologySpecimenPage />} />
      <Route path="/ai" element={<AiPage />} />
      <Route path="/progress" element={<ProgressPage />} />
      <Route path="/profile" element={<ProfilePage />} />
      <Route path="/profile/subscriptions" element={<SubscriptionsPage />} />
      <Route path="/profile/referrals" element={<ReferralPage />} />
      <Route path="/profile/favorites" element={<FavoritesPage />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
