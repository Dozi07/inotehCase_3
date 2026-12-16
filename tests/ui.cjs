const {chromium} = require("playwright");
const assert = require("node:assert/strict");

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROME_PATH});
  try {
    const page = await browser.newPage({baseURL:process.env.BASE_URL || "http://127.0.0.1:8080"});
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.goto("/");
    await page.getByText("Обзор процессов").waitFor();
    await page.getByText("Запустить проверку →").click();
    await page.getByRole("button",{name:"Проверить систему"}).click();
    await page.getByRole("checkbox").check();
    if (process.env.WITH_DATA) {
      // The isolated integration database contains both original and damaged REPO files.
      const versions = page.getByLabel("Сделки РЕПО",{exact:true});
      const files = (await (await page.request.get("/api/uploads?dataset_key=calypso_repo_trades")).json()).items;
      await versions.selectOption(files.at(-1).upload_id);
      await page.getByRole("button",{name:"Запустить проверку"}).click();
      await page.getByRole("button",{name:"Повторить шаг"}).click();
      await page.locator(".flow .completed").nth(5).waitFor();
      const id = page.url().split("/").pop();
      const excel = await page.request.get("/api/export/"+id);
      assert.equal((await excel.body()).subarray(0,2).toString(),"PK");
      const print = await page.request.get("/api/print/"+id);
      assert.match(await print.text(),/Формирование отчёта/);
      await page.goto("/profiles");
      await page.locator("tbody tr").first().waitFor();
    }
    await page.goto("/rules");
    await page.getByPlaceholder("Код, поле или причина").fill("REPO_DIRTY_PRICE");
    await page.locator("details summary").first().click();
    await page.getByText("REPO_DIRTY_PRICE_NONNEGATIVE",{exact:true}).waitFor();
    assert.deepEqual(errors,[]);
    console.log("UI OK");
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
