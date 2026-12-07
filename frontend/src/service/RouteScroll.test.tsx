import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation, useNavigate } from "react-router-dom";
import { RouteScroll } from "./RouteScroll";

let y = 0;
let limit = 2000;
let resized: (() => void) | undefined;

function Pages() {
  const navigate = useNavigate();
  const location = useLocation();
  return <>
    <RouteScroll />
    <p>{location.pathname + location.search}</p>
    <button onClick={() => navigate("/games/steam:570")}>상세</button>
    <button onClick={() => navigate("?days=7")}>기간 변경</button>
    <button onClick={() => navigate(-1)}>뒤로</button>
    <button onClick={() => navigate(1)}>앞으로</button>
  </>;
}

beforeEach(() => {
  y = 0;
  limit = 2000;
  resized = undefined;
  vi.spyOn(window, "scrollY", "get").mockImplementation(() => y);
  vi.spyOn(window, "scrollX", "get").mockReturnValue(0);
  vi.spyOn(window, "scrollTo").mockImplementation((_x, top) => { y = Math.min(Number(top), limit); });
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: () => void) { resized = callback; }
    observe() {}
    disconnect() {}
  });
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

function openList() {
  render(<MemoryRouter initialEntries={["/games"]}><Pages /></MemoryRouter>);
  y = 780;
  fireEvent.scroll(window);
}

it("starts a new page at the top and restores each entry on Back and Forward", () => {
  openList();
  fireEvent.click(screen.getByRole("button", { name: "상세" }));
  expect(y).toBe(0);
  y = 240;
  fireEvent.scroll(window);
  fireEvent.click(screen.getByRole("button", { name: "뒤로" }));
  expect(screen.getByText("/games")).toBeVisible();
  expect(y).toBe(780);
  fireEvent.click(screen.getByRole("button", { name: "앞으로" }));
  expect(y).toBe(240);
});

it("preserves the position for a period query change on the same screen", () => {
  openList();
  fireEvent.click(screen.getByRole("button", { name: "기간 변경" }));
  expect(screen.getByText("/games?days=7")).toBeVisible();
  expect(y).toBe(780);
});

it("restores after asynchronously loaded content grows", () => {
  openList();
  fireEvent.click(screen.getByRole("button", { name: "상세" }));
  limit = 100;
  fireEvent.click(screen.getByRole("button", { name: "뒤로" }));
  expect(y).toBe(100);
  limit = 2000;
  resized?.();
  expect(y).toBe(780);
});

it("keeps the outgoing position when a query change temporarily collapses the list", () => {
  openList();
  // Layout can clamp the viewport before the new route's layout effect runs.
  limit = 100;
  y = 100;
  fireEvent.click(screen.getByRole("button", { name: "기간 변경" }));
  expect(y).toBe(100);
  limit = 2000;
  resized?.();
  expect(y).toBe(780);
});

it("stops delayed restoration as soon as the user scrolls", () => {
  openList();
  fireEvent.click(screen.getByRole("button", { name: "상세" }));
  limit = 100;
  fireEvent.click(screen.getByRole("button", { name: "뒤로" }));
  fireEvent.wheel(window);
  y = 55;
  fireEvent.scroll(window);
  limit = 2000;
  resized?.();
  expect(y).toBe(55);
});
