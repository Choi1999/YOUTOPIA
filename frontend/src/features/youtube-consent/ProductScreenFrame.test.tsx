import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { ThemeProvider } from "../../theme/ThemeProvider";
import { ProductScreenFrame } from "./ProductScreenFrame";

function open(path: string) {
  window.history.replaceState({ idx: 0 }, "", path);
  render(<BrowserRouter><ThemeProvider><Routes>
    <Route path="/games" element={<h1>게임 목록</h1>} />
    <Route path="/admin" element={<h1>관리자 홈</h1>} />
    <Route path="*" element={<ProductScreenFrame service title="직접 접속한 화면">내용</ProductScreenFrame>} />
  </Routes></ThemeProvider></BrowserRouter>);
}

it("keeps a directly opened public screen inside the service when going back", async () => {
  open("/games/steam:570");
  fireEvent.click(screen.getByRole("button", { name: "← 뒤로" }));
  expect(await screen.findByRole("heading", { name: "게임 목록" })).toBeVisible();
  expect(window.location.pathname).toBe("/games");
});

it("returns a directly opened admin detail to the admin home", async () => {
  open("/admin/users/synthetic-user");
  fireEvent.click(screen.getByRole("button", { name: "← 뒤로" }));
  expect(await screen.findByRole("heading", { name: "관리자 홈" })).toBeVisible();
  expect(window.location.pathname).toBe("/admin");
});
