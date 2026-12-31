import React, { useEffect, useRef, useState } from 'react';
import type { MouseEvent, ReactNode, Ref } from 'react';
import { motion, useReducedMotion } from 'framer-motion';
import { create } from 'zustand';
import { SceneImageCard } from './SceneImageCard';
import { loadEndings, type EndingArchiveItem } from './api/gameApi';

export const endingArchiveHref = '#endings';
const chapterSelectionHref = '#chapters';
type GamePage = 'chapters' | 'chat' | 'endings';

function GameNavigationLabel({ label }: { label: string }) {
  return (
    <>
      <span className="sr-only">{label}</span>
      <span className="game-header-tab-label" aria-hidden="true">
        {label.split(' ').map((word) => (
          <span className="game-header-tab-word" key={word}>
            {Array.from(word, (letter, index) => <span key={index}>{letter}</span>)}
          </span>
        ))}
      </span>
    </>
  );
}

export function GameNavigation({ activePage }: { activePage: GamePage }) {
  function keepChapterSelectionPosition(event: MouseEvent<HTMLAnchorElement>) {
    if (activePage === 'chapters' && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
      event.preventDefault();
    }
  }

  return (
    <nav className="game-header-nav" aria-label="화면 이동">
      <a
        className="game-header-tab game-header-tab--chapter"
        href={chapterSelectionHref}
        aria-current={activePage === 'chapters' ? 'page' : undefined}
        onClick={keepChapterSelectionPosition}
      >
        <GameNavigationLabel label="챕터 선택" />
      </a>
      <a
        className="game-header-tab game-header-tab--archive"
        href={endingArchiveHref}
        aria-current={activePage === 'endings' ? 'page' : undefined}
      >
        <GameNavigationLabel label="엔딩 기록실" />
      </a>
    </nav>
  );
}

type TextSize = 'small' | 'normal' | 'large';
type AnimationSpeed = 'slow' | 'normal' | 'fast';
type GamePreferences = {
  textSize: TextSize;
  animationSpeed: AnimationSpeed;
  music: boolean;
  sound: boolean;
  update: (preferences: Partial<Omit<GamePreferences, 'update'>>) => void;
};

const useGamePreferences = create<GamePreferences>((set) => ({
  textSize: 'normal',
  animationSpeed: 'normal',
  music: true,
  sound: true,
  update: (preferences) => set(preferences),
}));

const motionDurations = { slow: 1.5, normal: 1, fast: 0.65 } as const;
export const useGameTextSize = () => useGamePreferences((state) => state.textSize);
export const useGameMotionScale = () => useGamePreferences((state) => motionDurations[state.animationSpeed]);

export function ReportIcon({ className = 'chat-status-art' }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="-0.75 -0.9 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M 2 5 C 5 3, 9 6, 13 4 Q 13.5 10.5, 12 17 C 8 19, 4 16, 1 18 Q 1.5 11.5, 2 5" />
      <path d="M 3.5 8 Q 6 7, 9 8" strokeWidth="0.8" />
      <path d="M 3 11 Q 5 10, 8.5 11" strokeWidth="0.8" />
      <path d="M 2.5 14 Q 5 13, 7 14" strokeWidth="0.8" />
      <path d="M 22 2 C 15 2.5, 13 8, 14 15 Q 15 16, 16 15.5 C 19 14.5, 21.5 9, 22 2 Z" strokeWidth="1" />
      <path d="M 22 2 C 17 7, 15.5 12, 15 15.5" strokeWidth="0.8" />
      <path d="M 16.94 9.03 Q 16.1 8.4, 15.5 7.6" strokeWidth="0.8" />
      <path d="M 15.44 13.23 Q 17.7 12.2, 19.5 10.6" strokeWidth="0.8" />
      <path d="M 14.2 15.2 L 13.3 17.8 L 12 21.5 L 14.5 19 L 15.8 15.5" />
      <path d="M 13.8 17.8 L 12 21.5" strokeWidth="0.8" />
    </svg>
  );
}

function HeaderIcon({ kind }: { kind: 'settings' | 'close' }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {kind === 'close' && <path d="m6 6 12 12M18 6 6 18" />}
      {kind === 'settings' && <>
        <path d="m10 3-.5 2.3-1.8.8-2-1-2.6 2.6 1 2-.8 1.8L1 12l.5 2.5 2.3.5.8 1.8-1 2 2.6 2.6 2-1 1.8.8.5 2.3h3l.5-2.3 1.8-.8 2 1 2.6-2.6-1-2 .8-1.8 2.3-.5.5-2.5-2.3-.5-.8-1.8 1-2-2.6-2.6-2 1-1.8-.8-.5-2.3Z" transform="translate(1 -.5) scale(.91)" />
        <circle cx="12" cy="12" r="3" />
      </>}
    </svg>
  );
}

export function GameHeader({
  title, headingId, headingRef, activePage,
}: {
  title: ReactNode;
  headingId?: string;
  headingRef?: Ref<HTMLHeadingElement>;
  activePage: Exclude<GamePage, 'chapters'>;
}) {
  const settingsRef = useRef<HTMLDialogElement>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const { textSize, animationSpeed, music, sound, update } = useGamePreferences();

  function showSettings() {
    const dialog = settingsRef.current;
    if (!dialog || dialog.open) return;
    dialog.showModal();
    setSettingsOpen(true);
  }

  return (
    <header className="game-header sticky top-0 z-50">
      {headingId
        ? <h1 className="game-header-title" id={headingId} ref={headingRef} tabIndex={-1}>{title}</h1>
        : <p className="game-header-title">{title}</p>}
      <button type="button" className="game-header-control game-settings-trigger" aria-label="설정" aria-haspopup="dialog" aria-controls="game-settings" aria-expanded={settingsOpen} onClick={showSettings}>
        <HeaderIcon kind="settings" />
      </button>
      <GameNavigation activePage={activePage} />
      <dialog
        id="game-settings"
        className="game-settings-dialog"
        ref={settingsRef}
        aria-labelledby="game-settings-title"
        onClose={() => { if (!settingsRef.current?.open) setSettingsOpen(false); }}
        onClick={(event) => {
          if (event.target !== event.currentTarget) return;
          const bounds = event.currentTarget.getBoundingClientRect();
          if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) event.currentTarget.close();
        }}
      >
        <form method="dialog" className="game-settings-form">
          <div className="game-panel-heading">
            <h2 id="game-settings-title">설정</h2>
            <button className="game-header-control" aria-label="설정 닫기"><HeaderIcon kind="close" /></button>
          </div>
          <label>텍스트 크기
            <select value={textSize} onChange={(event) => update({ textSize: event.target.value as TextSize })}>
              <option value="small">작게</option>
              <option value="normal">보통</option>
              <option value="large">크게</option>
            </select>
          </label>
          <label>배경음 <input type="checkbox" checked={music} onChange={(event) => update({ music: event.target.checked })} /></label>
          <label>효과음 <input type="checkbox" checked={sound} onChange={(event) => update({ sound: event.target.checked })} /></label>
          <label>애니메이션 속도
            <select value={animationSpeed} onChange={(event) => update({ animationSpeed: event.target.value as AnimationSpeed })}>
              <option value="slow">느리게</option>
              <option value="normal">보통</option>
              <option value="fast">빠르게</option>
            </select>
          </label>
        </form>
      </dialog>
    </header>
  );
}

export function EndingArchiveLayout({ chapters }: { chapters: readonly { id: string; title: string }[] }) {
  const [records, setRecords] = useState<EndingArchiveItem[] | null>(null);
  const [loadError, setLoadError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    loadEndings(controller.signal).then(setRecords).catch(() => { if (!controller.signal.aborted) setLoadError(true); });
    return () => controller.abort();
  }, []);
  const [filter, setFilter] = useState<string | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const latestRecordRef = useRef<HTMLElement>(null);
  const pendingJump = useRef(false);
  const reduceMotion = useReducedMotion();
  const motionScale = useGameMotionScale();
  const textSize = useGameTextSize();
  const latest = records?.[0];
  const chapterKey = (chapterId: string) => chapterId === 'ch1_revolution' ? 'french-revolution' : chapterId;
  const visibleEndings = (records ?? []).filter((record) => filter === null || chapterKey(record.chapter_id) === filter);

  useEffect(() => {
    window.scrollTo(0, 0);
    headingRef.current?.focus({ preventScroll: true });
  }, []);

  useEffect(() => {
    if (!pendingJump.current) return;
    pendingJump.current = false;
    latestRecordRef.current?.focus();
  }, [filter]);

  function openLatestRecord() {
    if (latestRecordRef.current) {
      latestRecordRef.current.focus();
      return;
    }
    pendingJump.current = true;
    setFilter(null);
  }

  return (
    <div className="ending-archive" data-game-text-size={textSize}>
      <GameHeader title="엔딩 기록실" activePage="endings" />
      <motion.main
        className="ending-archive-sheet"
        initial={reduceMotion ? false : { opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: reduceMotion ? 0 : 0.24 * motionScale, ease: 'easeOut' }}
      >
        <div className="ending-archive-summary">
          <h1 id="ending-archive-title" ref={headingRef} tabIndex={-1}>엔딩 기록</h1>
          {latest && (
            <section className="ending-latest" aria-labelledby="ending-latest-heading">
              <h2 id="ending-latest-heading">최근에 맞은 결말</h2>
              <button type="button" className="ending-latest-link" onClick={openLatestRecord}>{latest.ending_title}</button>
            </section>
          )}
        </div>
        <div className="ending-filters" role="group" aria-label="챕터 필터">
          <button type="button" aria-pressed={filter === null} onClick={() => setFilter(null)}>전체</button>
          {chapters.map((chapter) => (
            <button key={chapter.id} type="button" aria-pressed={filter === chapter.id} onClick={() => setFilter(chapter.id)}>{chapter.title}</button>
          ))}
        </div>
        {loadError && <p role="alert">엔딩 기록을 불러올 수 없습니다.</p>}
        {records && records.length === 0 && <p className="ending-empty" role="status">아직 저장된 엔딩이 없습니다.</p>}
        {records && records.length > 0 && visibleEndings.length === 0 && <p className="ending-empty" role="status">이 챕터에 기록된 엔딩이 없습니다.</p>}
        {visibleEndings.length > 0 && <motion.ul
          key={filter ?? 'all'}
          className="ending-grid"
          aria-label="엔딩 기록 목록"
          initial={reduceMotion ? false : 'hidden'}
          animate="visible"
          variants={{ visible: { transition: { staggerChildren: reduceMotion ? 0 : 0.1 * motionScale } } }}
        >
          {visibleEndings.map((ending) => {
            const chapterTitle = chapters.find((chapter) => chapter.id === chapterKey(ending.chapter_id))?.title;
            return (
              <motion.li
                key={ending.session_id}
                className="ending-card"
                variants={{
                  hidden: { opacity: 0, y: 10 },
                  visible: { opacity: 1, y: 0, transition: { duration: reduceMotion ? 0 : 0.26 * motionScale, ease: 'easeOut' } },
                }}
                whileHover={reduceMotion ? undefined : {
                  y: -4,
                  transition: { type: 'tween', duration: 0.18 * motionScale, ease: 'easeOut' },
                }}
              >
                <article
                  ref={latest?.session_id === ending.session_id ? latestRecordRef : undefined}
                  tabIndex={latest?.session_id === ending.session_id ? -1 : undefined}
                  aria-labelledby={`ending-title-${ending.session_id}`}
                >
                  <p className="ending-card-chapter">{chapterTitle}</p>
                  <h2 id={`ending-title-${ending.session_id}`}>{ending.ending_title}</h2>
                  <SceneImageCard sessionId={ending.session_id} entryTurn={ending.scene_image?.entry_turn ?? null} initialImage={ending.scene_image} />
                  {ending.epilogue && (
                    <section className="ending-detail-block">
                      <h3>에필로그</h3>
                      <p>{ending.epilogue}</p>
                    </section>
                  )}
                  {ending.real_history_diff && (
                    <section className="ending-detail-block">
                      <h3>실제 역사와의 비교</h3>
                      <p>{ending.real_history_diff}</p>
                    </section>
                  )}
                  <span className="ending-card-seal"><ReportIcon className="ending-card-report" /></span>
                </article>
              </motion.li>
            );
          })}
        </motion.ul>}
      </motion.main>
    </div>
  );
}
