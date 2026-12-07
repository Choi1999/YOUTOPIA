import { useLayoutEffect, useRef } from "react";
import { useLocation, useNavigationType } from "react-router-dom";

type Position = { x: number; y: number };

export function RouteScroll() {
  const location = useLocation();
  const navigation = useNavigationType();
  const positions = useRef(new Map<string, Position>());
  const previous = useRef<{ key: string; path: string } | null>(null);

  useLayoutEffect(() => {
    const previous = window.history.scrollRestoration;
    window.history.scrollRestoration = "manual";
    return () => { window.history.scrollRestoration = previous; };
  }, []);

  useLayoutEffect(() => {
    const saved = navigation === "POP" ? positions.current.get(location.key) : undefined;
    const samePage = previous.current?.path === location.pathname;
    const outgoing = previous.current ? positions.current.get(previous.current.key) : undefined;
    const target = saved ?? (samePage ? outgoing ?? { x: window.scrollX, y: window.scrollY } : { x: 0, y: 0 });
    previous.current = { key: location.key, path: location.pathname };
    positions.current.set(location.key, target);
    if (positions.current.size > 60) {
      positions.current.delete(positions.current.keys().next().value!);
    }

    let restoring = true;
    let observer: ResizeObserver | undefined;
    let timeout: ReturnType<typeof setTimeout> | undefined;
    const save = () => {
      if (!restoring) positions.current.set(location.key, { x: window.scrollX, y: window.scrollY });
    };
    const stop = () => {
      restoring = false;
      observer?.disconnect();
      clearTimeout(timeout);
      window.removeEventListener("wheel", stop);
      window.removeEventListener("touchstart", stop);
      window.removeEventListener("pointerdown", stop);
      window.removeEventListener("keydown", stop);
    };
    const restore = () => {
      if (!restoring) return;
      window.scrollTo(target.x, target.y);
      if (Math.abs(window.scrollY - target.y) < 2 && Math.abs(window.scrollX - target.x) < 2) stop();
    };
    window.addEventListener("scroll", save, { passive: true });
    restore();
    if (restoring) {
      // A list can still be loading when Back restores its history entry.
      // Retry as content grows, but never fight a user's next interaction.
      if (typeof ResizeObserver !== "undefined") {
        observer = new ResizeObserver(restore);
        observer.observe(document.body);
      }
      timeout = setTimeout(stop, 3000);
      window.addEventListener("wheel", stop, { passive: true });
      window.addEventListener("touchstart", stop, { passive: true });
      window.addEventListener("pointerdown", stop, { passive: true });
      window.addEventListener("keydown", stop);
    }
    return () => {
      stop();
      window.removeEventListener("scroll", save);
    };
  }, [location.key, location.pathname, navigation]);

  return null;
}
