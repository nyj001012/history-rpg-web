import React, { useRef, useState } from 'react';
import type { StartResponse, TurnResponse } from './api/gameApi';

const presets = ['몰락한 귀족', '혁명군 행동대장', '눈치 빠른 빵집 주인', '시대를 잘못 탄 관광객'];

type SetupProps = {
  pending: boolean;
  error?: string;
  onStart: (text: string | null) => void;
};

export function PersonaSetup({ pending, error, onStart }: SetupProps) {
  const [draft, setDraft] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const text = draft.trim() ? draft : null;
  const tooLong = Array.from(draft).length > 300;
  return (
    <main className="chapter-chat persona-setup">
      <form className="persona-sheet" onSubmit={(event) => {
        event.preventDefault();
        if (!tooLong && !pending) dialog.current?.showModal();
      }}>
        <h1 id="persona-title">당신은 어떤 사람입니까?</h1>
        <div className="persona-presets">
          {presets.map((preset) => (
            <button type="button" key={preset} disabled={pending} aria-pressed={draft === preset}
              onClick={() => { setDraft(preset); input.current?.focus(); }}>
              {preset}
            </button>
          ))}
        </div>
        <input ref={input} aria-labelledby="persona-title" value={draft} autoFocus
          enterKeyHint="go" autoComplete="off" aria-invalid={tooLong} disabled={pending}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && (event.nativeEvent.isComposing || event.keyCode === 229)) {
              event.preventDefault();
            }
          }}
          onChange={(event) => setDraft(event.target.value)} />
        {tooLong && <p role="alert">300자 이내로 입력하세요.</p>}
        {pending && <p role="status">첫 장면을 준비하고 있습니다.</p>}
        {error && <p role="alert">{error}</p>}
      </form>
      <dialog ref={dialog} className="chat-dialog persona-confirm" aria-labelledby="persona-question"
        onClose={() => input.current?.focus()}>
        <p>{text ?? '역사의 한 장면에서, 운명이 정해 준 인물로 살아갑니다.'}</p>
        <h2 id="persona-question">이대로 시작하시겠습니까?</h2>
        <form method="dialog">
          <button>다시 생각해 보겠습니다.</button>
          <button type="button" disabled={pending} onClick={() => {
            dialog.current?.close();
            onStart(text);
          }}>맞습니다.</button>
        </form>
      </dialog>
    </main>
  );
}

export function PersonaHud({ session }: { session: StartResponse | TurnResponse }) {
  const { stats, persona } = session;
  return (
    <section className="persona-hud" aria-label="주인공 정보">
      <header className="chat-panel-heading"><span>제 {session.turn} 턴</span><h2>인물 기록</h2></header>
      <dl>
        {persona.map(({ key, value }) => <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}
      </dl>
      <div className="persona-scores">
        {([['신뢰도', stats.trust], ['재력', stats.wealth], ['영향력', stats.influence]] as const)
          .map(([label, value]) => (
            <div key={label}>
              <span>{label} <strong>{value}</strong></span>
              <meter aria-label={label} aria-valuenow={value} min={0} max={100} value={value} />
            </div>
          ))}
      </div>
    </section>
  );
}
