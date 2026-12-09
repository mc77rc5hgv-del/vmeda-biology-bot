import { subscriptionPath } from "../lib/subscriptions";
import { useEffect, useRef } from "react";
import { ArrowLeft, BookOpenCheck, ChevronRight, Layers, ListChecks, Lock, Microscope, Sparkles, SquareCheckBig } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, Navigate, useLocation, useNavigate, useParams } from "react-router-dom";
import { enterSubject, hasContentSession, fetchAccessStatus, fetchLearningState, fetchSubjectDetail, isRealBackedSubject } from "../lib/api";
import { formatMaterialCount } from "../lib/format";
import { subjectIcon } from "../lib/subjectIcons";
import { hapticSelection, useTelegramBackButton } from "../lib/telegram";
import { PressableCard } from "../components/Card";
import { Icon } from "../components/Icon";
import { ProgressBar } from "../components/ProgressBar";
import { Skeleton } from "../components/Skeleton";
import { StateMessage } from "../components/StateMessage";
import styles from "./Subject.module.css";

export function SubjectPage({ program = false }: { program?: boolean }) {
  const { subjectId = "" } = useParams();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const queryClient = useQueryClient();
  const visited = useRef("");
  const entryMutation = useMutation({mutationFn: () => enterSubject(subjectId), onSuccess: (data) => {
    queryClient.setQueryData(["access", subjectId], data);
    void queryClient.invalidateQueries({queryKey: ["subscription"]});
  }});
  useEffect(() => {
    if (hasContentSession() && ["biology", "physics", "chemistry"].includes(subjectId) && visited.current !== subjectId) {
      visited.current = subjectId;
      entryMutation.mutate();
    }
  }, [subjectId, entryMutation]);
  const biochemistryMenu = subjectId === "biochemistry" && !program;
  useTelegramBackButton(() => navigate(program ? "/subjects/biochemistry" : "/"));

  const subjectQuery = useQuery({
    queryKey: ["subject", subjectId],
    queryFn: () => fetchSubjectDetail(subjectId),
  });
  const accessQuery = useQuery({
    queryKey: ["access", subjectId],
    queryFn: () => fetchAccessStatus(subjectId),
  });
  const learningQuery = useQuery({ queryKey: ["learning"], queryFn: fetchLearningState });

  if (program && subjectId !== "biochemistry") return <Navigate to={`/subjects/${subjectId}`} replace />;

  if (subjectQuery.isLoading || accessQuery.isLoading || entryMutation.isPending) {
    return (
      <div className="screen">
        <Skeleton height={28} width="60%" />
        <Skeleton height={60} radius="16px" />
        {Array.from({ length: 4 }).map((_, i) => (
          <Skeleton key={i} height={64} radius="16px" />
        ))}
      </div>
    );
  }

  if (subjectQuery.isError || !subjectQuery.data) {
    return (
      <div className="screen">
        <StateMessage title="Предмет не найден" onRetry={() => subjectQuery.refetch()} />
      </div>
    );
  }

  const subject = subjectQuery.data;
  if (accessQuery.isError || !accessQuery.data) {
    return <div className="screen"><StateMessage title="Не удалось проверить доступ" body="Повтори проверку. Твоя подписка не изменена." onRetry={() => accessQuery.refetch()} /></div>;
  }
  if (accessQuery.data.subscriptionRequired && subjectId !== "anatomy") {
    return <Navigate to={subscriptionPath(subjectId, pathname)} replace />;
  }
  const locked = !accessQuery.data.canOpenSubject;
  const totalMaterials = subject.sections.reduce((sum, section) => sum + section.itemCount, 0);
  const completedMaterials = learningQuery.data?.completedBySubject[subject.id] ?? 0;
  const readiness = totalMaterials ? Math.min(100, Math.round((completedMaterials / totalMaterials) * 100)) : 0;

  return (
    <div className="screen">
      {program && <Link className={styles.programBack} to="/subjects/biochemistry"><ArrowLeft size={18} aria-hidden="true" />К биохимии</Link>}
      <div className={styles.header}>
        {entryMutation.isError && <StateMessage title="Не удалось открыть доступ" onRetry={() => entryMutation.mutate()} />}
        <div className={styles.titleRow}>
          <span className={styles.subjectIcon} aria-hidden="true"><Icon icon={subjectIcon(subject.id)} size={24} /></span>
          <div className={styles.titleCopy}>
            <h1 className={styles.title}>{program ? "Программа" : subject.title}</h1>
            {!locked && !biochemistryMenu && totalMaterials > 0 && <span className={styles.subtitle}>{formatMaterialCount(totalMaterials)}</span>}
          </div>
        </div>
        {locked && subjectId !== "anatomy" ? (
          <StateMessage
            icon={Lock}
            title="Раздел пока недоступен"
            body={accessQuery.data?.lockedReason ?? subject.lockedReason ?? "Открой доступ через подписку или рефералов."}
          />
        ) : !locked && !biochemistryMenu && (
          <div className={styles.readinessRow}>
            <ProgressBar percent={readiness} color={`var(--subject-${subject.accent}-fg)`} label="Готовность" />
            <span className={styles.readinessValue}>Изучено {completedMaterials} · {readiness}%</span>
          </div>
        )}
      </div>

      {subject.id === "anatomy" && (
        <PressableCard
          className={[styles.sectionRow, styles.anatomyExamRow].join(" ")}
          aria-label="Открыть экзаменационные тесты по анатомии"
          onClick={() => {
            hapticSelection();
            navigate("/tests/anatomy");
          }}
        >
          <span className={styles.anatomyExamIcon} aria-hidden="true">
            <Icon icon={BookOpenCheck} size={20} />
          </span>
          <div className={styles.anatomyExamContent}>
            <div className={styles.anatomyExamTitle}>Экзаменационный тест</div>
            <div className={styles.anatomyExamDescription}>Вопросы по темам · пояснения · работа над ошибками</div>
          </div>
          <Icon icon={ChevronRight} size={18} color="currentColor" />
        </PressableCard>
      )}

      {subject.id === "anatomy" && locked && (
        <StateMessage
          icon={Lock}
          title="Курс анатомии"
          body={accessQuery.data.lockedReason ?? "Материалы курса пока недоступны."}
          actionLabel="Выбрать подписку"
          onRetry={accessQuery.data.subscriptionRequired ? () => navigate(subscriptionPath(subjectId, pathname)) : undefined}
        />
      )}

      {subject.id === "histology" && !locked && (
        <div className={styles.sectionList}>
          {[
            { title: "Экзамен", path: "/histology/exam", icon: BookOpenCheck },
            { title: "ДИАГНОСТИКИ", path: "/histology/diagnostics", icon: Microscope },
          ].map(({ title, path, icon }) => (
            <PressableCard
              key={path}
              className={[styles.sectionRow, styles.histologyExamRow].join(" ")}
              onClick={() => { hapticSelection(); navigate(path); }}
            >
              <span className={styles.histologyExamIcon} aria-hidden="true">
                <Icon icon={icon} size={21} />
              </span>
              <div className={styles.anatomyExamContent}>
                <div className={styles.anatomyExamTitle}>{title}</div>
              </div>
              <Icon icon={ChevronRight} size={18} color="currentColor" />
            </PressableCard>
          ))}
        </div>
      )}

      {!locked && biochemistryMenu && (
        <div className={styles.sectionList}>
          {[
            { title: "Программа", label: "Занятия и материалы курса", icon: Layers, path: "program" },
            { title: "Зачёт", label: "Вопросы с ответами и схемами, билеты", icon: BookOpenCheck, path: "credit" },
          ].map(({ title, label, icon, path }) => (
            <PressableCard key={path} className={styles.sectionRow} onClick={() => {
              hapticSelection();
              navigate(`/subjects/biochemistry/${path}`);
            }}>
              <span className={styles.sectionIcon} aria-hidden="true"><Icon icon={icon} size={20} /></span>
              <div className={styles.sectionCopy}>
                <div className={styles.sectionTitle}>{title}</div>
                <div className={styles.sectionCount}>{label}</div>
              </div>
              <Icon icon={ChevronRight} size={18} />
            </PressableCard>
          ))}
        </div>
      )}

      {!locked && !biochemistryMenu && (
        <>
          <h2 className={styles.sectionsHeading}>Разделы</h2>
          <div className={styles.sectionList}>
            {subject.sections.filter((section) => !(subject.id === "histology" && section.id === "specimens")).map((section) => (
              <PressableCard
                key={section.id}
                className={styles.sectionRow}
                onClick={() => {
                  hapticSelection();
                  // Реальные предметы: раздел может содержать сотни/тысячи элементов (см.
                  // web_api/content.py) — сначала список (SectionPage), а не сразу материал #1.
                  // Mock-предметы (Этап 2): такого списка нет, старое поведение не трогаем.
                  if (isRealBackedSubject(subject.id)) {
                    navigate(`/subjects/${subject.id}/sections/${section.id}`);
                  } else {
                    navigate(`/materials/${subject.id}/${section.id}/1`);
                  }
                }}
              >
                <span className={styles.sectionIcon} aria-hidden="true">
                  <Icon icon={section.kind === "grouped" ? Layers : ListChecks} size={20} />
                </span>
                <div className={styles.sectionCopy}>
                  <div className={styles.sectionTitle}>{section.title}</div>
                  {section.itemCount > 0 && (
                    <div className={styles.sectionCount}>{formatMaterialCount(section.itemCount)}</div>
                  )}
                </div>
                <Icon icon={ChevronRight} size={18} color="var(--ink-secondary)" />
              </PressableCard>
            ))}
          </div>

          {subject.hasAi && (
            <PressableCard
              className={[styles.sectionRow, styles.aiRow].join(" ")}
              aria-label={`Открыть VMEDA AI по предмету ${subject.title}`}
              onClick={() => {
                hapticSelection();
                navigate(`/ai?subject=${encodeURIComponent(subject.id)}&mode=photo`);
              }}
            >
              <div className={styles.aiContent}>
                <span className={styles.aiIcon} aria-hidden="true">
                  <Icon icon={Sparkles} size={18} />
                </span>
                <div>
                  <div className={styles.aiTitle}>VMEDA AI</div>
                  <div className={styles.aiDescription}>Сфотографируй задание — AI разберёт его по материалам курса</div>
                </div>
              </div>
              <Icon icon={ChevronRight} size={18} color="currentColor" />
            </PressableCard>
          )}

          {!isRealBackedSubject(subject.id) && (
            <PressableCard
              className={styles.sectionRow}
              onClick={() => {
                hapticSelection();
                navigate(`/tests/${subject.id}`);
              }}
            >
              <div>
                <div className={styles.sectionTitle}>Тест по предмету</div>
                <div className={styles.sectionCount}>Проверить себя</div>
              </div>
              <Icon icon={SquareCheckBig} size={18} color="var(--ink-secondary)" />
            </PressableCard>
          )}
        </>
      )}
    </div>
  );
}
