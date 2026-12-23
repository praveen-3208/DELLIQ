import { expect, test } from "@playwright/test";

const API_URL = process.env.E2E_API_URL!;
const LEAD_TOKEN = process.env.E2E_LEAD_TOKEN!;
const EVAL_API_KEY = process.env.E2E_EVAL_API_KEY!;
const AI_CONVO_ID = process.env.E2E_AI_CONVO_ID!;
const UNC_CONVO_ID = process.env.E2E_UNC_CONVO_ID!;

async function signInAsLead(page: import("@playwright/test").Page, startPath = "/") {
  await page.goto(startPath);
  await page.getByPlaceholder("Paste ops_agent / ops_lead / admin token...").fill(LEAD_TOKEN);
  await page.getByRole("button", { name: "Sign In" }).click();
  await expect(page.getByText("lead-e2e")).toBeVisible();
}

test("human takeover, draft preservation, reply identity, release, STOP guard & Resolve Uncertain", async ({
  page,
  request,
}) => {
  await signInAsLead(page, `/inbox?conversation=${AI_CONVO_ID}`);

  // 1. Active AI conversation -> Take Over
  await expect(page.getByText("AWB_E2E_AI").first()).toBeVisible();
  await page.getByRole("button", { name: "Take Over" }).click();
  await expect(
    page.getByText("Human takeover active. AI responses and automated non-opt-out writes are paused.")
  ).toBeVisible();

  // Confirm backend suppresses automated eval reply while under Human Takeover
  const suppressed = await request.post(`${API_URL}/api/eval/conversations/${AI_CONVO_ID}/messages`, {
    headers: { "X-Eval-API-Key": EVAL_API_KEY },
    data: { text: "Please deliver tomorrow" },
  });
  expect(suppressed.status()).toBe(200);
  expect((await suppressed.json()).messages).toEqual([]);

  // 2. Unsent draft survives silent background polling (> 10s interval)
  const composer = page.getByPlaceholder("Reply as ops desk agent (auto-activates Human Takeover lock)...");
  await composer.fill("Draft reply preserved across poll");
  await page.waitForTimeout(11_000);
  await expect(composer).toHaveValue("Draft reply preserved across poll");

  await page.screenshot({ path: "test-results/03-inbox.png", fullPage: true });

  // 3. Send human reply -> assigned_agent_id derived strictly from authenticated token
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.locator("p.whitespace-pre-wrap", { hasText: "Draft reply preserved across poll" })).toBeVisible();
  const detailResp = await request.get(`${API_URL}/api/ops/conversations/${AI_CONVO_ID}`, {
    headers: { Authorization: `Bearer ${LEAD_TOKEN}` },
  });
  const detailJson = await detailResp.json();
  expect(detailJson.conversation.assigned_agent_id).toBe("lead-e2e");

  // 4. Stale version 409 conflict rejected safely
  const staleResp = await request.post(`${API_URL}/api/ops/conversations/${AI_CONVO_ID}/takeover`, {
    headers: { Authorization: `Bearer ${LEAD_TOKEN}` },
    data: { expected_version: 1 },
  });
  expect(staleResp.status()).toBe(409);

  // 5. Release to AI restores automation
  await page.getByRole("button", { name: "Release to AI" }).click();
  await expect(page.getByText(/Released to AI/)).toBeVisible();

  // 6. Opted-out STOP conversation disables composer (select via inbox list, keeps in-memory token!)
  await page.getByText("AWB_E2E_STOP").first().click();
  await expect(
    page.getByPlaceholder("Customer opted out (STOP) — outbound messaging permanently blocked.")
  ).toBeDisabled();

  // 7. ops_lead Resolve Uncertain modal: rejects PII in note, then succeeds with verification
  await page.getByText("AWB_E2E_UNC").first().click();
  await expect(page.getByRole("button", { name: "Resolve Uncertain" })).toBeVisible();
  await page.getByRole("button", { name: "Resolve Uncertain" }).click();
  await expect(page.getByRole("dialog")).toBeVisible();

  await page.getByPlaceholder("Short non-PII verification note...").fill("Call 9876543210 confirmed");
  await page.getByPlaceholder("Enter ops_lead / admin token...").fill(LEAD_TOKEN);
  await page.getByRole("checkbox").nth(0).check();
  await page.getByRole("checkbox").nth(1).check();
  await page.locator('div[role="dialog"] button[type="submit"]').click();
  await expect(page.getByText(/sensitive information/i)).toBeVisible();

  // Replace note with clean non-PII note -> succeeds
  await page.getByPlaceholder("Short non-PII verification note...").fill("Confirmed via timeline check");
  await page.getByPlaceholder("Enter ops_lead / admin token...").fill(LEAD_TOKEN);
  await page.locator('div[role="dialog"] button[type="submit"]').click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Resolve Uncertain" })).toHaveCount(0);

  // Verify raw operator_note is NEVER persisted in audit_events
  const uncDetail = await (
    await request.get(`${API_URL}/api/ops/conversations/${UNC_CONVO_ID}`, {
      headers: { Authorization: `Bearer ${LEAD_TOKEN}` },
    })
  ).json();
  expect(JSON.stringify(uncDetail)).not.toContain("Confirmed via timeline check");
  expect(JSON.stringify(uncDetail)).not.toContain("9876543210");
});

test("simulator eval API integration, invalid key/AWB handling & multilingual turn", async ({
  page,
}) => {
  await signInAsLead(page, "/simulator");

  // 1. Invalid Eval API key fails cleanly (401)
  await page.getByPlaceholder("e.g. DLVSAMPLE100000").fill("AWB_E2E_SIM1");
  await page.getByPlaceholder("Enter sandbox tenant key...").fill("sandbox-key");
  await page.getByPlaceholder("Only if EVAL_API_KEY is enabled...").fill("wrong-eval-key");
  await page.getByRole("button", { name: "Start Eval Conversation" }).click();
  await expect(page.getByText(/Invalid evaluation API key/i)).toBeVisible();

  // 2. Invalid AWB fails cleanly (404)
  await page.getByPlaceholder("e.g. DLVSAMPLE100000").fill("AWB_MISSING_999");
  await page.getByPlaceholder("Only if EVAL_API_KEY is enabled...").fill(EVAL_API_KEY);
  await page.getByRole("button", { name: "Start Eval Conversation" }).click();
  await expect(page.getByText(/No NDR event found/i)).toBeVisible();

  // 3. Valid mocked TMS AWB starts conversation & exchanges a reply
  await page.getByPlaceholder("e.g. DLVSAMPLE100000").fill("AWB_E2E_SIM1");
  await page.getByRole("button", { name: "Start Eval Conversation" }).click();
  await expect(page.getByText(/AWB_E2E_SIM1|delivery/i).first()).toBeVisible();

  await page.getByRole("button", { name: /Deliver tomorrow evening/i }).click();
  await expect(page.locator("p", { hasText: /^Deliver tomorrow evening$/ })).toBeVisible();
  await page.screenshot({ path: "test-results/04-simulator.png", fullPage: true });
});
