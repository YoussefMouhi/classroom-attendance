const { chromium } = require("playwright");
const assert = require("node:assert/strict");

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM_PATH || undefined,
    args: ["--no-sandbox"],
  });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, acceptDownloads: true });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(process.env.ATTENDANCE_URL || "http://127.0.0.1:5071");
    await page.getByLabel("Email").fill("demo@example.test");
    await page.getByLabel("Password", { exact: true }).fill(process.env.ATTENDANCE_TEST_PASSWORD);
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("heading", { name: "Dashboard" }).waitFor();
    await page.getByRole("link", { name: "Students", exact: true }).click();
    await page.getByText("170 students · Page 1 of 7").waitFor();
    await page.getByRole("link", { name: "Next" }).click();
    await page.getByText("170 students · Page 2 of 7").waitFor();
    await page.getByRole("link", { name: "Sessions", exact: true }).click();
    await page.getByLabel("Starts at").fill("10:00");
    await page.getByLabel("Ends at").fill("11:00");
    await page.getByRole("button", { name: "Create session" }).click();
    await page.getByRole("button", { name: "Start attendance" }).click();
    await page.locator("#pending-total").getByText("170", { exact: true }).waitFor();
    assert.equal(await page.locator("#roster tbody tr").count(), 170);
    await page.getByRole("button", { name: "Select visible" }).click();
    await page.getByRole("button", { name: "Save selected" }).click();
    await page.locator("#pending-total").getByText("0", { exact: true }).waitFor();
    await page.getByRole("link", { name: "Review pending" }).click();
    assert.equal(await page.getByLabel("Pending only").isChecked(), true);
    await page.getByText("No students match the current filters.").waitFor();
    await page.getByLabel("Pending only").uncheck();
    assert.equal(await page.locator("#roster tbody tr").count(), 170);
    await page.getByRole("button", { name: "Complete collection" }).click();
    await page.getByRole("button", { name: "Finalize attendance" }).click();
    const downloaded = page.waitForEvent("download");
    await page.getByRole("link", { name: "Export attendance" }).click();
    assert.equal((await downloaded).suggestedFilename(), "attendance.csv");
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole("button", { name: "Toggle navigation" }).click();
    await page.getByRole("link", { name: "Analytics" }).click();
    await page.getByRole("heading", { name: "Analytics" }).waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
    assert.equal(await page.locator("html").getAttribute("data-theme"), "dark");
    await page.getByRole("button", { name: "Toggle color theme" }).click();
    assert.equal(await page.locator("html").getAttribute("data-theme"), "light");
    assert.deepEqual(errors, []);
    process.stdout.write("Chromium passed desktop login and 170-student attendance, CSV download, and mobile navigation/theme.\n");
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
