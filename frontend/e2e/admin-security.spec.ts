import { expect, test, type Page } from "@playwright/test";

// These are invented credentials for a dedicated disposable fixture. Never use
// browser_operator: other real-backend projects rely on its unchanged password.
const adminLogin = "browser_security_operator";
const oldPassword = "synthetic administrator security password 1234";
const newPassword = "synthetic changed security password 5678";
const wrongPassword = "synthetic incorrect security password 9012";
const memberPassword = "synthetic security member password 3456";
const passwordPath = "/api/v1/admin/auth/password";

async function readIdentity(page: Page, path = "/api/v1/admin/auth/me") {
  return page.evaluate(async (endpoint) => {
    const response = await fetch(endpoint, { credentials: "same-origin", cache: "no-store" });
    return { status: response.status, body: await response.json() };
  }, path);
}

async function adminSignIn(page: Page, password: string) {
  await page.goto("/admin/login");
  await page.getByLabel("관리자 로그인명", { exact: true }).fill(adminLogin);
  await page.getByLabel("비밀번호", { exact: true }).fill(password);
  const response = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/v1/admin/auth/login" && r.request().method() === "POST");
  await page.getByRole("button", { name: "로그인", exact: true }).click();
  return response;
}

async function noStoredPasswords(page: Page) {
  const stored = await page.evaluate(() => ({
    local: Object.entries(localStorage), session: Object.entries(sessionStorage),
    history: history.state, location: location.href, body: document.body.innerText,
  }));
  const serialized = JSON.stringify(stored);
  for (const password of [oldPassword, newPassword, wrongPassword, memberPassword])
    expect(serialized).not.toContain(password);
}

test("real ADMIN password rotation denies USER and revokes the old session without persisting fields", async ({ browser, page, baseURL }) => {
  expect(process.env.YOUTOPIA_REAL_ADMIN_SECURITY_E2E).toBe("true");
  const origin = new URL(baseURL!).origin;
  const blocked: string[] = [];
  await page.context().route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.protocol === "https:" && url.hostname === "fonts.googleapis.com" && route.request().resourceType() === "stylesheet") {
      await route.fulfill({ status: 200, contentType: "text/css", body: "/* Local synthetic font replacement; API transport remains real Spring. */" }); return;
    }
    if (url.origin !== origin || /\/chat\/answers$/.test(url.pathname)) {
      blocked.push(url.origin + url.pathname); await route.abort(); return;
    }
    await route.continue();
  });

  await test.step("USER cannot see the form or call the real ADMIN password endpoint", async () => {
    await page.goto("/login");
    await page.getByRole("button", { name: "회원가입하기" }).click();
    const dialog = page.getByRole("dialog");
    const email = "admin-security-" + crypto.randomUUID() + "@example.invalid";
    await dialog.getByLabel("이메일", { exact: true }).fill(email);
    await dialog.getByLabel("비밀번호 (15~128자)", { exact: true }).fill(memberPassword);
    await dialog.getByLabel("비밀번호 확인", { exact: true }).fill(memberPassword);
    await dialog.getByRole("button", { name: "회원가입", exact: true }).click();
    await expect(dialog).not.toBeVisible();
    await page.getByLabel("이메일 주소", { exact: true }).fill(email);
    await page.getByLabel("비밀번호", { exact: true }).fill(memberPassword);
    await page.getByRole("button", { name: "로그인", exact: true }).click();
    await expect(page).toHaveURL(/\/dashboard$/);
    await page.goto("/admin/security");
    await expect(page.getByRole("heading", { name: "접근 권한이 없습니다.", exact: true })).toBeVisible();
    await expect(page.getByRole("form", { name: "관리자 비밀번호 변경" })).toHaveCount(0);
    const denied = await page.evaluate(async ({ endpoint, currentPassword, nextPassword }) => {
      const identity = await (await fetch("/api/v1/auth/me", { cache: "no-store" })).json();
      const token = await (await fetch("/api/v1/auth/csrf", { cache: "no-store" })).json();
      const response = await fetch(endpoint, {
        method: "POST", credentials: "same-origin", cache: "no-store",
        headers: { "Content-Type": "application/json", "X-CSRF-TOKEN": token.token, "X-Youtopia-Account": identity.id },
        body: JSON.stringify({ requestKey: crypto.randomUUID(), currentPassword, newPassword: nextPassword }),
      });
      return { status: response.status, body: await response.json() };
    }, { endpoint: passwordPath, currentPassword: memberPassword, nextPassword: newPassword });
    expect(denied.status).toBe(403); expect(denied.body.code).toBe("ACCESS_DENIED");
    await noStoredPasswords(page);
    await page.context().clearCookies();
  });

  expect((await adminSignIn(page, oldPassword)).status()).toBe(200);
  await page.goto("/admin/security");
  const form = page.getByRole("form", { name: "관리자 비밀번호 변경", exact: true });
  await expect(form).toBeVisible();
  const originalIdentity = await readIdentity(page);
  expect(originalIdentity.status).toBe(200); expect(originalIdentity.body.kind).toBe("ADMIN");
  const oldSession = await browser.newContext({ baseURL, storageState: await page.context().storageState(), serviceWorkers: "block" });
  const oldPage = await oldSession.newPage();
  await oldSession.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.protocol === "https:" && url.hostname === "fonts.googleapis.com" && route.request().resourceType() === "stylesheet") {
      await route.fulfill({ status: 200, contentType: "text/css", body: "/* Local synthetic font replacement; API transport remains real Spring. */" }); return;
    }
    if (url.origin !== origin || /\/chat\/answers$/.test(url.pathname)) {
      blocked.push(url.origin + url.pathname); await route.abort(); return;
    }
    await route.continue();
  });
  try {
    await oldPage.goto("/admin/security");
    await expect(oldPage.getByRole("form", { name: "관리자 비밀번호 변경", exact: true })).toBeVisible();
    let mutations = 0;
    page.on("request", (request) => {
      if (new URL(request.url()).pathname === passwordPath && request.method() === "POST") mutations++;
    });

    await test.step("confirmation mismatch causes zero POST requests and stores no password", async () => {
      await form.getByLabel("현재 비밀번호", { exact: true }).fill(oldPassword);
      await form.getByLabel("새 비밀번호 (15~128자)", { exact: true }).fill(newPassword);
      await form.getByLabel("새 비밀번호 확인", { exact: true }).fill(wrongPassword);
      await form.getByRole("button", { name: "관리자 비밀번호 변경", exact: true }).click();
      await expect(page.getByRole("alert")).toHaveText("새 비밀번호가 서로 일치하지 않습니다.");
      expect(mutations).toBe(0);
      for (const input of await form.locator("input").all()) await expect(input).toHaveAttribute("type", "password");
      await noStoredPasswords(page);
    });

    await test.step("wrong current password sends one request and preserves the real ADMIN session", async () => {
      await form.getByLabel("현재 비밀번호", { exact: true }).fill(wrongPassword);
      await form.getByLabel("새 비밀번호 확인", { exact: true }).fill(newPassword);
      const response = page.waitForResponse((r) => new URL(r.url()).pathname === passwordPath && r.request().method() === "POST");
      await form.getByRole("button", { name: "관리자 비밀번호 변경", exact: true }).click();
      const rejected = await response;
      expect(rejected.status()).toBe(401); expect((await rejected.json()).code).toBe("INVALID_CREDENTIALS");
      await expect(page.getByRole("alert")).toHaveText("현재 비밀번호가 올바른지 확인해 주세요.");
      await expect(form).toBeVisible();
      const retained = await readIdentity(page);
      expect(retained.status).toBe(200); expect(retained.body.authVersion).toBe(originalIdentity.body.authVersion);
      expect(mutations).toBe(1);
      await noStoredPasswords(page);
    });

    await test.step("real successful rotation is single-shot and invalidates a copied old session", async () => {
      await form.getByLabel("현재 비밀번호", { exact: true }).fill(oldPassword);
      const response = page.waitForResponse((r) => new URL(r.url()).pathname === passwordPath && r.request().method() === "POST");
      await form.getByRole("button", { name: "관리자 비밀번호 변경", exact: true }).dblclick();
      const changed = await response;
      expect(changed.status()).toBe(200);
      expect((await changed.json()).operationId).toMatch(/^[0-9a-f-]{36}$/i);
      await expect(page).toHaveURL(/\/admin\/login$/);
      await expect(page.getByRole("status").filter({ hasText: "비밀번호를 변경했습니다. 새 비밀번호로 다시 로그인해 주세요." })).toBeVisible();
      await expect(page.getByLabel("비밀번호", { exact: true })).toHaveValue("");
      expect(mutations).toBe(2);
      await noStoredPasswords(page);
      expect((await readIdentity(oldPage)).status).toBe(401);
      await oldPage.reload();
      await expect(oldPage).toHaveURL(/\/admin\/login$/);
      await expect(oldPage.getByRole("form", { name: "관리자 비밀번호 변경", exact: true })).toHaveCount(0);
    });

    await test.step("old password fails and only the new password signs in", async () => {
      expect((await adminSignIn(page, oldPassword)).status()).toBe(401);
      await expect(page.getByLabel("관리자 로그인명", { exact: true })).toBeVisible();
      expect((await adminSignIn(page, newPassword)).status()).toBe(200);
      await page.goto("/admin/security");
      await expect(page.getByRole("form", { name: "관리자 비밀번호 변경", exact: true })).toBeVisible();
      const current = await readIdentity(page);
      expect(current.status).toBe(200); expect(current.body.id).toBe(originalIdentity.body.id);
      expect(BigInt(current.body.authVersion)).toBe(BigInt(originalIdentity.body.authVersion) + 1n);
      await expect(page.getByLabel("현재 비밀번호", { exact: true })).toHaveValue("");
      await expect(page.getByLabel("새 비밀번호 (15~128자)", { exact: true })).toHaveValue("");
      await expect(page.getByLabel("새 비밀번호 확인", { exact: true })).toHaveValue("");
      expect(mutations).toBe(2);
      await noStoredPasswords(page);
    });
    expect(blocked).toEqual([]);
  } finally { await oldSession.close(); }
});
