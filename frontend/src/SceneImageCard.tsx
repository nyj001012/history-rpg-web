import React, { useEffect, useState } from 'react';
import type { SceneImageStatus } from './api/gameApi';

interface SceneImageCardProps {
  sessionId: string;
  entryTurn: number | null;
  initialImage: SceneImageStatus | null;
}

export function SceneImageCard(props: SceneImageCardProps) {
  return <SceneImageEntry key={JSON.stringify([props.sessionId, props.entryTurn])} {...props} />;
}

function SceneImageEntry({ sessionId, entryTurn, initialImage }: SceneImageCardProps) {
  const incomingImage = initialImage?.entry_turn === entryTurn ? initialImage : null;
  const [image, setImage] = useState(incomingImage);
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const pending = image?.status === 'pending';

  useEffect(() => {
    if (incomingImage === null) return;
    setImage((current) => {
      if (current === null || incomingImage.status === 'ready') return incomingImage;
      if (current.status === 'ready' || incomingImage.status === 'pending') return current;
      return incomingImage;
    });
  }, [incomingImage]);

  useEffect(() => {
    if (entryTurn === null || !pending) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;

    const applyStatus = (status: SceneImageStatus) => {
      if (!controller.signal.aborted) {
        setImage((current) => current?.status === 'pending' ? status : current);
      }
    };
    const poll = async () => {
      try {
        const response = await fetch(`/api/game/sessions/${encodeURIComponent(sessionId)}/scene-images/${entryTurn}`, { signal: controller.signal });
        if (response.status === 404) {
          applyStatus({ status: 'fallback', entry_turn: entryTurn, reason: 'unavailable' });
          return;
        }
        if (response.ok) {
          const result = await response.json();
          if (result.session_id === sessionId && result.scene_image?.entry_turn === entryTurn) {
            applyStatus(result.scene_image);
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
  }, [sessionId, entryTurn, pending]);

  if (pending) return <div className="chat-scene chat-scene-fallback" role="status">장면 이미지를 생성하고 있습니다.</div>;
  if (image?.status !== 'ready' || failedUrl === image.image_url) return <section className="chat-scene chat-scene-fallback" aria-label="장면 이미지 대체 카드">장면 이미지를 표시할 수 없습니다.</section>;
  return <figure className="chat-scene"><img src={image.image_url} alt="장면 이미지" onError={() => setFailedUrl(image.image_url)} /></figure>;
}
