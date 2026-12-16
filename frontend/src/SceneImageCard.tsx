import React, { useEffect, useState } from 'react';
import type { SceneImageStatus } from './api/gameApi';

export function SceneImageCard({ sessionId, entryTurn, initialImage }: { sessionId: string; entryTurn: number | null; initialImage: SceneImageStatus | null }) {
  const [image, setImage] = useState(initialImage);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setImage(initialImage);
    setFailed(false);
    if (!entryTurn || initialImage?.status !== 'pending') return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const response = await fetch(`/api/game/sessions/${encodeURIComponent(sessionId)}/scene-images/${entryTurn}`, { signal: controller.signal });
        if (response.status === 404) {
          if (!controller.signal.aborted) setImage({ status: 'fallback', entry_turn: entryTurn, reason: 'unavailable' });
          return;
        }
        if (response.ok) {
          const result = await response.json();
          if (!controller.signal.aborted && result.session_id === sessionId && result.scene_image?.entry_turn === entryTurn) {
            setImage(result.scene_image);
            if (result.scene_image.status !== 'pending') return;
          }
        }
      } catch {
        if (controller.signal.aborted) return;
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 2000);
    };
    timer = setTimeout(poll, 2000);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [sessionId, entryTurn, initialImage?.status]);

  if (image?.status === 'pending') return <div className="chat-scene chat-scene-fallback" role="status">장면 이미지를 생성하고 있습니다.</div>;
  if (!image || image.status === 'fallback' || failed) return <section className="chat-scene chat-scene-fallback" aria-label="장면 이미지 대체 카드">장면 이미지를 표시할 수 없습니다.</section>;
  return <figure className="chat-scene"><img src={image.image_url} alt="장면 이미지" onError={() => setFailed(true)} /></figure>;
}
