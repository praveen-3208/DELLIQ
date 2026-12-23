import { expect, test } from "@playwright/test";

const API_URL = process.env.E2E_API_URL!;
const AGENT_TOKEN = process.env.E2E_AGENT_TOKEN!;
const LEAD_TOKEN = process.env.E2E_LEAD_TOKEN!;

test("startup, healthz, security headers, auth lifecycle, RBAC & all 7 views", async ({
  page,
  request,
}) => {
  const consoleErrors: string[] = [];
  page.on("pageerror", (err) => consoleErrors.push(err.message));

  // 1. Backend /healthz reports connected isolated DB + hardened headers
  const hz = await request.get(`${API_URL}/healthz`);
  expect(hz.status()).toBe(200);
  const hzBody = await hz.json();
  expect(hzBody.status).toBe("ok");
  expect(hzBody.database.connected).toBe(true);
  expect(hz.headers()["x-content-type-options"]).toBe("nosniff");
  expect(hz.headers()["x-frame-options"]).toBe("DENY");
  expect(hz.headers()["server"]).toBeUndefined();

  // 2. Frontend initial Sign-In render + security headers
  const homeResp = await page.goto("/");
  expect(homeResp?.status()).toBe(200);
  expect(homeResp?.headers()["x-content-type-options"]).toBe("nosniff");
  expect(homeResp?.headers()["x-frame-options"]).toBe("DENY");
  expect(homeResp?.headers()["x-powered-by"]).toBeUndefined();
  expect(homeResp?.headers()["content-security-policy"]).toBeTruthy();

  await expect(page.getByText("DELLIQ Ops Sign-In")).toBeVisible();
  await page.screenshot({ path: "test-results/01-signin.png", fullPage: true });

  // 3. Invalid token rejected (401), shell stays locked, storage remains empty
  await page.getByPlaceholder("Paste ops_agent / ops_lead / admin token...").fill("wrong-token");
  await page.getByRole("button", { name: "Sign In" }).click();
  await expect(page.getByText("Invalid or revoked operator Bearer token (401).")).toBeVisible();
  expect(await page.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);

  // 4. Sign in as ops_agent -> RBAC hides lead controls & backend blocks /api/ops/system (403)
  await page.getByPlaceholder("Paste ops_agent / ops_lead / admin token...").fill(AGENT_TOKEN);
  await page.getByRole("button", { name: "Sign In" }).click();
  await expect(page.getByText("agent-e2e")).toBeVisible();
  await expect(page.getByText("ops_agent", { exact: true })).toBeVisible();
  expect(await page.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);

  const sysForbidden = await request.get(`${API_URL}/api/ops/system`, {
    headers: { Authorization: `Bearer ${AGENT_TOKEN}` },
  });
  expect(sysForbidden.status()).toBe(403);

  // Navigate via SPA link (preserves strictly in-memory token)
  await page.getByRole("link", { name: "Unified Inbox" }).click();
  await page.getByText("AWB_E2E_UNC").first().click();
  await expect(page.getByText("AWB_E2E_UNC").first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Resolve Uncertain" })).toHaveCount(0);

  // Sign out clears in-memory session immediately
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByText("DELLIQ Ops Sign-In")).toBeVisible();
  expect(await page.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);

  // 5. Sign in as ops_lead -> Overview screenshot + all 7 views navigate cleanly via SPA links
  await page.getByPlaceholder("Paste ops_agent / ops_lead / admin token...").fill(LEAD_TOKEN);
  await page.getByRole("button", { name: "Sign In" }).click();
  await expect(page.getByText("lead-e2e")).toBeVisible();
  await expect(page.getByText("ops_lead", { exact: true })).toBeVisible();

  await page.getByRole("link", { name: "Overview" }).click();
  await expect(page.getByText("DELLIQ Overview")).toBeVisible();
  await expect(page.getByText("Total NDR Shipments")).toBeVisible();
  await page.screenshot({ path: "test-results/02-overview.png", fullPage: true });

  for (const [linkName, expectedText] of [
    ["NDR Shipments", "AWB_E2E_AI"],
    ["Unified Inbox", "Unified Inbox"],
    ["Chat Simulator", "Start Eval Conversation"],
    ["Evaluation Reports", "Evaluation"],
    ["Cost Monitor", "Cost"],
    ["System Status", "Platform Health"],
  ] as const) {
    await page.getByRole("link", { name: linkName }).click();
    await expect(page.getByText(expectedText).first()).toBeVisible();
  }

  // Full page reload clears strictly in-memory token (zero browser storage persistence)
  await page.reload();
  await expect(page.getByText("DELLIQ Ops Sign-In")).toBeVisible();
  expect(await page.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);
  expect(consoleErrors).toEqual([]);
});
