// What the page scripts ask of a browser, for the tests that run them in node: elements that keep their children,
// their text and their listeners. Nothing is laid out or drawn.
class El {
  constructor(tag = "div") {
    this.tag = tag;
    this.kids = [];
    this.on = {};
    this.attrs = {};
    this.dataset = {};
    this.found = {};
    this.style = {setProperty() {}};
    this.hidden = false;
    this.value = "";
    const names = new Set();
    this.classList = {
      add: (...x) => x.forEach((n) => names.add(n)), remove: (...x) => x.forEach((n) => names.delete(n)),
      contains: (n) => names.has(n), toggle: (n, on = !names.has(n)) => (on ? names.add(n) : names.delete(n), on),
    };
  }
  set textContent(text) { this.kids = [String(text)]; }
  get textContent() { return this.kids.map((x) => typeof x === "string" ? x : x.data ?? x.textContent).join(""); }
  set innerHTML(_markup) { this.content = {firstElementChild: new El("svg")}; }
  get children() { return this.kids.filter((x) => x instanceof El); }
  get childElementCount() { return this.children.length; }
  get firstElementChild() { return this.children[0]; }
  get lastElementChild() { return this.children.at(-1); }
  get lastChild() { return this.kids.at(-1); }
  append(...nodes) { for (const x of nodes) { if (x instanceof El) x.parent = this; this.kids.push(x); } }
  prepend(...nodes) { for (const x of nodes) if (x instanceof El) x.parent = this; this.kids.unshift(...nodes); }
  replaceChildren(...nodes) { this.kids = []; this.append(...nodes); }
  replaceWith(node) { const at = this.parent.kids.indexOf(this); node.parent = this.parent; this.parent.kids[at] = node; }
  after(node) { node.parent = this.parent; this.parent.kids.splice(this.parent.kids.indexOf(this) + 1, 0, node); }
  remove() { this.removed = true; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  removeAttribute(name) { delete this.attrs[name]; }
  getAttribute(name) { return this.attrs[name] ?? null; }
  addEventListener(type, work) { (this.on[type] ??= []).push(work); }
  async fire(type) { for (const work of this.on[type] || []) await work({preventDefault() {}, target: this}); }
  click() { return this.disabled ? undefined : this.fire("click"); }
  querySelector(what) { return this.found[what] ??= new El(what); }
  querySelectorAll() { return []; }
  getBoundingClientRect() { return {left: 0, right: 0}; }
  focus() {}
  scrollIntoView() {}
  all() { return [this, ...this.children.flatMap((x) => x.all())]; }
  named(text) { return this.all().find((x) => x.tag === "button" && x.textContent === text); }
}
const byId = {};
const document = {
  getElementById: (id) => byId[id] ??= new El(),
  createElement: (tag) => new El(tag),
  createTextNode: (data) => ({data}),
  querySelector: () => null,
  querySelectorAll: () => [],
  hidden: false,
  addEventListener() {},
  body: new El("body"),
  head: new El("head"),
  readyState: "complete",
};
const location = {hash: "", pathname: "/", assign(to) { this.went = to; }, replace(to) { this.went = to; }};
const history = {replaceState() {}};
const scrollTo = () => {};
class ResizeObserver { observe() {} }
const window = {addEventListener() {}, scrollTo};
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
// an answer that comes when the test says so
const later = () => { let come; const answer = new Promise((done) => { come = done; }); answer.come = come; return answer; };
const answered = (status, body, type = "application/json") =>
  ({ok: status < 400, status, headers: {get: () => type}, json: async () => JSON.parse(typeof body === "string" ? body : JSON.stringify(body))});
