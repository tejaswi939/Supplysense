/** End-to-end test: real browser, real API, real PostgreSQL (the supplysense_test database, never your data).
 *  node e2e/run.mjs [folder for screenshots]     Needs PostgreSQL running and Chrome or Edge installed. */
import { execFileSync, spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const front = fileURLToPath(new URL("..", import.meta.url));
const back = join(front, "../backend");
const work = mkdtempSync(join(tmpdir(), "supplysense-e2e-"));
const shots = process.argv[2];
if (shots) mkdirSync(shots, { recursive: true });
const python = process.env.PYTHON ?? join(homedir(), ".venvs/supplysense", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const chrome = [process.env.CHROME, "C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "/usr/bin/google-chrome", "/usr/bin/chromium"].find((p) => p && existsSync(p));
const envFile = readFileSync(process.env.SUPPLYSENSE_ENV_FILE ?? join(homedir(), ".supplysense/backend.env"), "utf8");
const testDb = envFile.match(/^SUPPLYSENSE_TEST_DATABASE_URL=(.+)$/m)[1].trim();
if (!testDb.endsWith("_test")) throw new Error("refusing to run: not a test database");
const env = { ...process.env, SUPPLYSENSE_DATABASE_URL: testDb, API_URL: "http://127.0.0.1:8100" };
const children = [];
let output = "";
const start = (cmd, args, cwd) => {
  const child = spawn(cmd, args, { cwd, env, stdio: ["ignore", "pipe", "pipe"] });
  for (const stream of [child.stdout, child.stderr]) stream.on("data", (d) => (output = (output + d).slice(-4000)));
  child.on("exit", (code) => code && (output += `\n${args.join(" ").slice(0, 80)} ended with code ${code}\n`));
  children.push(child);
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;
const finish = async (code) => {
  for (const c of children) c.kill();
  await sleep(500);
  rmSync(work, { recursive: true, force: true, maxRetries: 5 });
  process.exit(code);
};
setTimeout(() => { console.log("FAIL timed out"); void finish(1); }, 250_000).unref();

process.on("uncaughtException", (e) => { console.log("FAIL", e.message, "\n" + output); void finish(1); });
const vite = "node_modules/vite/bin/vite.js";
const site = join(work, "site"); // the production build, as users would get it
execFileSync(process.execPath, [vite, "build", "--outDir", site], { cwd: front, env, stdio: "ignore" });
execFileSync(python, ["-m", "alembic", "upgrade", "head"], { cwd: back, env, stdio: "ignore" });
start(python, ["-m", "uvicorn", "app.main:app", "--port", "8100", "--no-access-log"], back);
start(process.execPath, [vite, "preview", "--outDir", site, "--port", "5200", "--strictPort"], front);
start(chrome, ["--headless=new", "--remote-debugging-port=9334", "--no-first-run", `--user-data-dir=${join(work, "browser")}`, "about:blank"], front);
const until = async (what, probe) => {
  for (let i = 0; i < 100; i++) { const v = await probe().catch(() => null); if (v) return v; await sleep(200); }
  throw new Error(`${what} did not start`);
};
await until("the application", async () => (await fetch("http://localhost:5200/api/v1/health/ready")).ok);
const page = await until("the browser", async () => (await (await fetch("http://127.0.0.1:9334/json")).json()).find((t) => t.type === "page"));

const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => (ws.onopen = r));
let n = 0;
const waiting = new Map();
const problems = [];
ws.onmessage = (m) => {
  const d = JSON.parse(m.data);
  if (d.id) waiting.get(d.id)(d.result ?? d.error);
  if (d.method === "Runtime.exceptionThrown") problems.push(d.params.exceptionDetails.exception?.description ?? d.params.exceptionDetails.text);
  if (d.method === "Runtime.consoleAPICalled" && ["error", "warning"].includes(d.params.type)) problems.push(d.params.args.map((a) => a.value ?? a.description).join(" ").slice(0, 400));
};
const cdp = (method, params = {}) => new Promise((r) => { waiting.set(++n, r); ws.send(JSON.stringify({ id: n, method, params })); });
const js = async (expression) => (await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result?.value;
const wait = async (name, expression, ms = 8000) => {
  for (const end = Date.now() + ms; Date.now() < end; await sleep(80)) if (await js(expression)) return true;
  console.log("FAIL", name, "|", ((await js("document.body.innerText")) ?? "").replace(/\s+/g, " ").slice(0, 1200));
  await shot("failure");
  throw new Error("stopped at the first failure");
};
const q = JSON.stringify;
const sees = async (text) => (await wait(`expected "${text}"`, `document.body.innerText.replace(/\\s+/g," ").includes(${q(text)})`)) && console.log("ok  ", text);
// buttons in an open dialog come first
const button = (name) => `[...(document.querySelector('dialog[open]')??document).querySelectorAll('a,button')].find(e=>(e.getAttribute('aria-label')??e.innerText.trim())===${q(name)}&&!e.disabled)`;
const click = async (name) => (await wait(`button "${name}"`, `!!${button(name)}`)) && js(`${button(name)}.click()`);
const control = (label, nth) => `[...(document.querySelector('dialog[open]')??document).querySelectorAll('label,[aria-label]')].filter(l=>l.matches('label')?l.innerText.trim().split('\\n')[0].replace(' (optional)','')===${q(label)}:l.matches('input,select')&&l.getAttribute('aria-label')===${q(label)}).map(l=>l.control??l)[${nth}]`;
const fill = async (label, value, nth = 0) => {
  if (!(await wait(`field "${label}"`, `!!${control(label, nth)}`))) return;
  if (await js(`${control(label, nth)}.matches('select,[type=date],[type=time]')`)) {
    if (await js(`${control(label, nth)}.matches('select')`)) await wait(`option "${value}" in "${label}"`, `[...${control(label, nth)}.options].some(o=>o.text.startsWith(${q(value)}))`);
    return js(`(()=>{const e=${control(label, nth)};const v=e.matches('select')?[...e.options].find(o=>o.text.startsWith(${q(value)})).value:${q(value)};Object.getOwnPropertyDescriptor(Object.getPrototypeOf(e),'value').set.call(e,v);e.dispatchEvent(new Event(e.matches('select')?'change':'input',{bubbles:true}))})()`);
  }
  await js(`(()=>{const e=${control(label, nth)};e.focus();e.select()})()`);
  await cdp("Input.insertText", { text: value });
};
const key = async (name) => { for (const type of ["keyDown", "keyUp"]) await cdp("Input.dispatchKeyEvent", { type, key: name, code: name, windowsVirtualKeyCode: { Enter: 13, Escape: 27 }[name] }); };
const pick = async (label, text, nth = 0) => {
  await fill(label, text, nth);
  await wait(`choice "${text}"`, `[...document.querySelectorAll('[role=option]')].some(o=>o.innerText.includes(${q(text)}))&&document.querySelectorAll('[role=option]').length===1`);
  await key("Enter");
  await wait(`"${text}" is chosen`, `document.querySelectorAll("[role=option]").length===0`);
  await js("document.activeElement.blur()");
};
const go = async (menu) => click(menu);
const shot = async (name) => shots && writeFileSync(join(shots, `${name}.png`), Buffer.from((await cdp("Page.captureScreenshot")).data, "base64"));
const size = (width, height) => cdp("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 600 });
const upload = async (name, text) => {
  const file = join(work, name);
  writeFileSync(file, text);
  const { root } = await cdp("DOM.getDocument");
  const { nodeId } = await cdp("DOM.querySelector", { nodeId: root.nodeId, selector: "input[type=file]" });
  await cdp("DOM.setFileInputFiles", { nodeId, files: [file] });
};
const day = (offset) => new Date(Date.now() + offset * 86_400_000).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });

try {
  await cdp("Runtime.enable");
  await cdp("Page.enable");
  await size(1360, 850);
  console.log("-- register");
  await cdp("Page.navigate", { url: "http://localhost:5200/register" });
  await fill("Company name", "E2E Traders");
  await fill("Your name", "Eve Tester");
  await fill("Email", `e2e-${Date.now()}@test.example`);
  await fill("Password", "a long test password");
  await click("Register");
  await sees("E2E Traders");

  console.log("-- import products, then add records by hand");
  await go("Import data");
  await sees("Name in the first row");
  await upload("p.csv", "sku,name,category,gst_rate,purchase_cost,selling_price,volume_m3,shelf_life_days,min_stock\nTEA,Assam Tea,Beverages,5,80,100,0.01,,20\n");
  await click("Check file");
  await sees("Nothing was saved. Correct these rows");
  await sees("less than or equal to 1");
  await upload("p.csv", "sku,name,category,gst_rate,purchase_cost,selling_price,volume_m3,shelf_life_days,min_stock\nTEA,Assam Tea,Beverages,5%,80,100,0.01,,20\nMILK,Fresh Milk,Dairy,5%,40,50,0.01,30,\n");
  await click("Check file");
  await sees("The file is correct. Nothing is saved yet.");
  await shot("import");
  await click("Save import");
  await sees("2 records new");
  await go("Warehouses");
  await click("Add warehouse");
  await fill("Code", "W1");
  await fill("Name", "Hyderabad Hub");
  await fill("Capacity, m³", "50");
  await click("Save");
  await sees("Hyderabad Hub");
  await go("Retailers");
  await click("Add retailer");
  await fill("Code", "R1");
  await fill("Name", "Corner Shop");
  await fill("Supplied from", "Hyderabad Hub");
  await fill("Deliveries from", "18:00");
  await fill("Deliveries until", "09:00");
  await click("Save");
  await sees("Closing time must be after opening time");
  await fill("Deliveries from", "09:00");
  await fill("Deliveries until", "18:00");
  await click("Save");
  await sees("09:00 to 18:00");
  await go("Products");
  await sees("Assam Tea");
  await click("Edit Assam Tea");
  await fill("GST %", "18");
  await click("Save");
  await sees("18%");
  await shot("products");
  await go("Suppliers");
  await click("Add supplier");
  await fill("Code", "S1");
  await fill("Name", "Tea Estate");
  await click("Save");
  await click("Tea Estate");
  await click("Add supplied product");
  await pick("Product", "Assam Tea");
  await fill("Unit cost", "78");
  await fill("Minimum order quantity", "10");
  await click("Save");
  await sees("Not known");

  console.log("-- stock");
  await go("Inventory");
  const receive = async (product, quantity, batch, expiry) => {
    await click("Record movement");
    await fill("Warehouse", "Hyderabad Hub");
    await pick("Product", product);
    await fill("Quantity", quantity);
    if (batch) { await fill("Batch code", batch); await fill("Expiry date", expiry); }
    await click("Record");
    await wait("dialog closes", "!document.querySelector('dialog[open]')");
  };
  await receive("Assam Tea", "10");
  await receive("Fresh Milk", "5", "M-LATE", day(25));
  await receive("Fresh Milk", "5", "M-SOON", day(6));
  await sees("Fresh Milk Hyderabad Hub 10 0 0 10");
  await fill("Show", "Below minimum");
  await wait("only tea is low", "!document.querySelector('table').innerText.includes('Fresh Milk')");
  await shot("inventory");

  console.log("-- order from draft to return");
  await go("Sales orders");
  await click("New order");
  await pick("Retailer", "Corner Shop");
  await pick("Product", "Fresh Milk");
  await fill("Quantity", "7");
  await click("Add product");
  await pick("Product", "Assam Tea", 1);
  await fill("Quantity", "12", 1);
  await shot("order-form");
  await sees("Estimated total with GST: ₹1,783.50");
  await click("Create draft");
  await sees("Order SO-000001");
  await sees("₹1,783.50");
  await click("Confirm");
  await sees("Assam Tea: 12 ordered, 10 available");
  await click("Confirm with the stock available");
  await sees("batch M-SOON (5), M-LATE (2)");
  await sees("₹1,547.50");
  await shot("order");
  await click("Dispatch");
  await click("Mark delivered");
  await click("Return Fresh Milk");
  await fill("Quantity", "99");
  await fill("Reason", "Leaking packs");
  await fill("Condition", "Damaged");
  await click("Record return");
  await sees("At most 7");
  await fill("Quantity", "2");
  await click("Record return");
  await sees("Leaking packs");
  await go("Inventory");
  await click("Movements");
  await sees("Returned MILK Fresh Milk Hyderabad Hub M-SOON 0 +2");
  await shot("movements");

  console.log("-- sales history and analysis");
  await go("Import data");
  await fill("What to import", "Sales history");
  await sees("order_number");
  await upload("s.csv", `order_number,order_date,retailer_code,sku,quantity,unit_price\nOLD-1,${day(-5)},R1,TEA,20,90\n`);
  await click("Check file");
  await click("Save import");
  await sees("1 orders new");
  await go("Sales analysis");
  // 7x50 + 10x100 - 2x50 returned + 20x90
  await sees("₹3,050.00");
  await wait("chart is drawn", "!!document.querySelector('.recharts-line-curve')");
  await shot("analysis");
  await fill("Group by", "By product");
  await sees("Assam Tea 2 32 30 2");
  await shot("analysis-product");

  console.log("-- forecast");
  await go("Import data");
  await fill("What to import", "Sales history");
  await upload("h.csv", "order_number,order_date,retailer_code,sku,quantity,unit_price\n" + Array.from({ length: 180 }, (_, i) => ["TEA", "MILK"].map((sku) => `H-${i},${day(-1 - i)},R1,${sku},${sku === "TEA" ? 10 : 1 + (i % 3)},90\n`).join("")).join(""));
  await click("Check file");
  await click("Save import");
  await sees("180 orders new");
  await go("Demand forecast");
  await sees("There is no daily forecast yet.");
  await click("Create forecast");
  await wait("the forecast is made", "document.body.innerText.includes('How accurate is it?')", 40_000);
  console.log("ok   the forecast is made");
  await click("Assam Tea");
  await sees("Assam Tea, Hyderabad Hub: units ordered by day");
  await wait("the band is drawn", "!!document.querySelector('.recharts-area-area')");
  await shot("forecast");
  await fill("Forecast by", "Monthly");
  await sees("A monthly forecast needs 10 complete months");

  console.log("-- replenishment, purchase order, transfer");
  await go("Replenishment");
  await sees("2 forecast products have no supplier with a known lead time");
  await go("Suppliers");
  await click("Tea Estate");
  await click("Edit Assam Tea");
  await fill("Average lead time, days", "4");
  await click("Save");
  await sees("4 days");
  await go("Replenishment");
  await click("Calculate");
  await sees("Urgent Buy");
  await js("document.querySelector('details').open=true");
  await sees("4 days of lead time, plus 7 until you order again");
  await shot("replenishment");
  await click("Select this page");
  await click("Create draft orders");
  await click("PO-000001");
  await sees("Purchase order PO-000001");
  await click("Mark as ordered");
  await sees("Placed");
  await click("Receive goods");
  await fill("Good units", "90");
  await fill("Damaged units", "2");
  await shot("receive");
  await click("Book goods");
  await sees("Partially received");
  await shot("purchase");
  await go("Warehouses");
  await click("Add warehouse");
  await fill("Code", "W2");
  await fill("Name", "Pune Hub");
  await fill("Capacity, m³", "20");
  await click("Save");
  await sees("Pune Hub");
  await go("Transfers");
  await click("New transfer");
  await fill("From", "Hyderabad Hub");
  await fill("To", "Pune Hub");
  await pick("Product", "Assam Tea");
  await fill("Quantity", "30");
  await click("Create draft");
  await sees("Transfer TR-000001");
  await click("Send goods");
  await sees("In transit");
  await click("Receive goods");
  await wait("the transfer has arrived", "!document.body.innerText.includes('Not yet')");
  await shot("transfer");
  await go("Inventory");
  await sees("Assam Tea Pune Hub 30 0 0 30");
  await sees("Assam Tea Hyderabad Hub 60 0 0 60 2");

  console.log("-- delivery route");
  const place = async (menu, name, lat, lon) => { await go(menu); await click(`Edit ${name}`); await fill("Latitude", lat); await fill("Longitude", lon); await click("Save"); await wait("saved", "!document.querySelector('dialog[open]')"); };
  await place("Warehouses", "Hyderabad Hub", "17.40", "78.40");
  await go("Products");
  await click("Edit Assam Tea");
  await fill("Weight per unit, kg", "5");
  await fill("Volume per unit, m³", "0.02");
  await click("Save");
  await wait("saved", "!document.querySelector('dialog[open]')");
  await go("Retailers");
  await click("Add retailer");
  await fill("Code", "R9");
  await fill("Name", "Night Shop");
  await fill("Supplied from", "Hyderabad Hub");
  await fill("Latitude", "17.45");
  await fill("Longitude", "78.42");
  await click("Save");
  await sees("Any time");
  await go("Vehicles and drivers");
  await click("Add vehicle");
  for (const [k, v] of [["Code", "TS09-1"], ["Type", "van"], ["Warehouse", "Hyderabad Hub"], ["Fuel", "Diesel"], ["Maximum load, kg", "750"], ["Load space, m³", "4"], ["Km per unit of fuel", "15"], ["Fixed cost per trip", "300"]]) await fill(k, v);
  await click("Save");
  await sees("750 kg, 4 m³");
  await shot("vehicles");
  await click("Drivers");
  await click("Add driver");
  for (const [k, v] of [["Code", "D1"], ["Name", "Dev Driver"], ["Warehouse", "Hyderabad Hub"], ["Cost per trip", "400"]]) await fill(k, v);
  await click("Save");
  await sees("Dev Driver");
  await go("Sales orders");
  await click("New order");
  await pick("Retailer", "Night Shop");
  await pick("Product", "Assam Tea");
  await fill("Quantity", "20");
  await click("Create draft");
  await click("Confirm");
  await sees("Confirmed");
  await go("Deliveries");
  await click("Plan deliveries");
  // a vehicle can only be sent on the day of its route, and late in the evening no time is left for one
  const late = Number(new Date().toLocaleTimeString("en-GB", { hour: "2-digit", timeZone: "Asia/Kolkata" }).slice(0, 2)) >= 22;
  if (!late) await fill("Day", day(0));
  await sees("Free on this day: 1 vehicle and 1 driver.");
  await sees("100 kg");
  await fill("Leave from", "00:00");
  await fill("Back by", "23:59");
  await fill("Diesel price per litre", "92");
  await shot("plan");
  await click("Plan 1 order");
  await wait("the route is planned", "document.body.innerText.includes('Planned routes')", 15000);
  await click("DR-000001");
  await sees("20 unit Assam Tea");
  const routePage = await js("location.pathname");
  await shot("route");
  if (late) console.log("SKIPPED sending the vehicle: too late in the day, run again before 22:00");
  else {
    await click("Send vehicle");
    await sees("Dispatched");
    await click("Not delivered SO-000002");
    await click("Record");
    await sees("Completed");
    await go("Deliveries");
    await sees("1 not delivered");
    await click("Plan deliveries");
    await fill("Day", day(0));
    await click("Plan 1 order");
    await click("DR-000002");
    await click("Send vehicle");
    await click("All delivered");
    await sees("Completed");
    await go("Inventory");
    await sees("Assam Tea Hyderabad Hub 40 0 0 40 2");
  }

  console.log("-- costs and profit");
  await go("Costs and profit");
  await sees("net revenue is not known, mostly imported past sales");
  // 7x50 + 10x100 - 2x50 returned, and 20x100 delivered by route at the second attempt
  await sees(`Net revenue with known cost ₹${late ? "1,250.00" : "3,250.00"}`);
  if (!late) await sees("Delivery cost ₹1,589.76");
  await sees("Holding cost per month");
  await shot("profit");
  await click("Use the last cost for Assam Tea");
  await sees("Purchase cost updated");
  await wait("nothing is left to check", "!document.body.innerText.includes('Purchase costs to check')");
  await js("[...document.querySelectorAll('input[type=checkbox]')][0].click()");
  await sees("Partly an estimate");
  await fill("Group by", "By product");
  await sees("Profit by product");
  await shot("profit-product");

  console.log("-- cancel, reload, phone width");
  await go("Sales orders");
  await click("New order");
  await pick("Retailer", "Corner Shop");
  await pick("Product", "Fresh Milk");
  await fill("Quantity", "1");
  await click("Create draft");
  await click("Confirm");
  await sees("Confirmed");
  await click("Cancel order");
  await sees("The reserved stock will be released.");
  await click("Cancel order");
  await sees("Cancelled");
  await cdp("Page.reload");
  await sees("Order SO-000003");
  await size(390, 800);
  for (const [path, text] of [["/orders", "SO-000003"], ["/orders/new", "New order"], ["/products", "Assam Tea"], ["/inventory", "On hand"], ["/analysis", "Net revenue before GST"], ["/forecast", "How accurate is it?"], ["/profit", "Profit before overheads"], ["/replenishment", "You order every"], ["/purchase-orders", "PO-000001"], ["/transfers", "TR-000001"], ["/routes", "DR-000001"], [routePage, "Night Shop"], ["/routes/plan", "Average speed, km/h"], ["/vehicles", "TS09-1"], ["/import", "What to import"]]) {
    await cdp("Page.navigate", { url: `http://localhost:5200${path}` });
    await sees(text);
    if (path === routePage && (await js("document.body.innerText.includes('Part of the order')"))) { failures++; console.log("FAIL a second attempt is shown as a part"); }
    if (await js("document.documentElement.scrollWidth>innerWidth")) { failures++; console.log("FAIL page is wider than the phone:", path); }
    await shot(`phone${path.replaceAll("/", "-").replace(/\d+/, "one")}`);
  }
  if (problems.length) { failures++; console.log("FAIL browser console:", problems); }
} catch (e) {
  failures++;
  console.log("FAIL", e.message);
}
console.log(failures ? `${failures} failed` : "all passed");
await finish(failures ? 1 : 0);
