const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { chromium } = require(process.argv[2] || "playwright");

async function main() {
  const browser = await chromium.launch({ executablePath: process.argv[3], headless: true, chromiumSandbox: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1050, height: 820 } });
    const pageErrors = [];
    page.on("pageerror", error => pageErrors.push(error.message));
    await page.goto(pathToFileURL(path.join(__dirname, "index.html")).href);
    const payload = JSON.parse(await page.locator("#m2-data").textContent());
    const groupFor = (text, kind) => payload.issue_links.find(group =>
      group.kind === kind && group.highlights.some(span => span.text === text));
    const citation = groupFor("근로기준법 제56조", "citation");
    const bullying = groupFor("태움", "topic");
    const fixedOT = groupFor("고정ＯＴ", "topic");
    assert.ok(citation && bullying && fixedOT);

    async function selectAndRead(group, expectedArticle, expectedMark) {
      const button = page.locator(`#issue-${group.issue_id}`);
      await button.click();
      assert.equal(await button.getAttribute("aria-pressed"), "true");
      assert.equal(await page.locator('nav button[aria-pressed="true"]').count(), 1);
      assert.equal(await page.locator("#selected").textContent(), group.label);
      assert.equal(await page.locator("#question").textContent(), payload.question);
      assert.deepEqual(await page.locator("#question mark").allTextContents(), [expectedMark]);

      const laws = await page.locator("#laws a").allTextContents();
      assert.deepEqual(laws, group.law_refs.map(ref => `${ref.law} ${ref.article}`));
      assert.ok(laws.some(law => law.endsWith(` ${expectedArticle}`)), "Expected legal reference absent");
      const confirm = await page.locator("#clarifications li").allTextContents();
      assert.deepEqual(confirm, group.clarifications.length ? group.clarifications : ["확인 질문이 없습니다."]);
      const caseLinks = await page.locator("#cases a").allTextContents();
      const caseLabels = [...group.precedents, ...group.administrative_cases]
        .map(entry => [entry.case_no, entry.title].filter(Boolean).join(" · "));
      assert.deepEqual(caseLinks, caseLabels);
      return laws;
    }

    const citationRefs = await selectAndRead(citation, "제56조", "근로기준법 제56조");
    const bullyingRefs = await selectAndRead(bullying, "제76조의2", "태움");
    assert.ok(!bullyingRefs.includes("근로기준법 제56조"));
    assert.ok(!citationRefs.includes("근로기준법 제76조의2"));
    await selectAndRead(citation, "제56조", "근로기준법 제56조");
    await selectAndRead(fixedOT, "제56조", "고정ＯＴ");
    await selectAndRead(bullying, "제76조의2", "태움");
    assert.deepEqual(pageErrors, []);
    console.log("Chrome PASS: five selections, exact selected grounds and question spans, no stale references");
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
