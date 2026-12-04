import { isKeyError, PROVIDERS, type Provider } from "../ai/provider.ts";
import {
  packageSource, parsePackageView, POST_LABELS, POST_PLATFORMS, postText, writePostDraft, type PackageView, type PostPlatform, type PostProduct,
} from "./post.ts";

type Invoke = <T>(command: string, args?: Record<string, unknown>) => Promise<T>;

export type PostDeps = {
  invoke: Invoke;
  /** The finished run's folder. */
  outputDir: string;
  /** What the AI may read about the product (never the affiliate link). */
  product(): PostProduct;
  provider(): Provider;
  /** Runs `action` with the session's AI key, asking for one first when there is none. */
  withKey(action: (key: string) => Promise<void>): void;
};

function element<K extends keyof HTMLElementTagNameMap>(tag: K, className = "", text = ""): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function button(label: string, className: string, title = ""): HTMLButtonElement {
  const node = element("button", className, label);
  node.type = "button";
  if (title) node.title = title;
  return node;
}

function copyButton(text: () => string, label = "Sao chép"): HTMLButtonElement {
  const node = button(label, "link copy");
  node.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(text());
      node.textContent = "Đã chép";
    } catch {
      node.textContent = "Không chép được";
    }
    window.setTimeout(() => { node.textContent = label; }, 1500);
  });
  return node;
}

/** Gói đăng bài (#1114) of a project's finished run: the package per platform, copy buttons, made again offline or by AI. */
export function mountPostPackage(host: HTMLElement, deps: PostDeps): void {
  let view: PackageView | null = null;
  let platform: PostPlatform = "tiktok";
  let busy = false;
  const box = element("section", "product-post");
  box.setAttribute("aria-label", "Gói đăng bài");
  const state = element("p", "hint product-post-state");
  state.setAttribute("role", "status");
  state.setAttribute("aria-live", "polite");
  host.replaceChildren(box);

  function field(label: string, value: string, multiline = false): HTMLElement {
    const row = element("div", "product-post-field");
    const head = element("div", "product-post-label");
    head.append(element("span", "", label), copyButton(() => value));
    row.append(head, element(multiline ? "pre" : "p", "product-post-text", value));
    return row;
  }

  function render(): void {
    if (!host.isConnected) return;
    const disclosure = element("p", "hint",
      `“Viết bằng AI” gửi tên, giá, điểm nổi bật và đối tượng của sản phẩm tới ${PROVIDERS[deps.provider()].label} bằng khóa của bạn; link affiliate không được gửi.`);
    const head = element("div", "product-post-head");
    head.append(element("h3", "", "Gói đăng bài"));
    const pack = view?.package ?? null;
    const actions = element("div", "product-post-actions");
    const offline = button(pack ? "Tạo lại bản nhanh" : "Tạo gói đăng bài", pack ? "link" : "btn primary",
      "Làm lại từ tên, giá và điểm nổi bật trong dự án, ngay trên máy");
    offline.addEventListener("click", () => void make());
    const ai = button("Viết bằng AI", "btn", "Nhờ AI viết tiêu đề, mô tả và hashtag; quy tắc đăng bài vẫn được kiểm tra");
    ai.addEventListener("click", () => deps.withKey((key) => makeWithAi(key)));
    offline.disabled = busy;
    ai.disabled = busy;
    if (!pack) {
      box.replaceChildren(head, element("p", "hint", "Chưa có gói đăng bài cho lần tạo này."), actions, state, disclosure);
      actions.append(offline, ai);
      return;
    }
    head.append(element("span", "hint", packageSource(pack)));
    const tabs = element("div", "seg posts-tabs product-post-tabs");
    tabs.setAttribute("role", "tablist");
    tabs.setAttribute("aria-label", "Nền tảng");
    for (const name of POST_PLATFORMS) {
      const tab = button(POST_LABELS[name], "");
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-selected", String(name === platform));
      tab.addEventListener("click", () => { platform = name; render(); });
      tabs.append(tab);
    }
    const post = pack.platforms[platform];
    const body = element("div", "product-post-body");
    body.setAttribute("role", "tabpanel");
    body.append(
      field("Tiêu đề A", post.titles[0]), field("Tiêu đề B", post.titles[1]), field("Mô tả", post.description, true),
      field("Hashtag", post.hashtags.join(" ")),
    );
    const whole = element("div", "product-post-actions");
    whole.append(copyButton(() => postText(post, 0), "Chép cả bài (tiêu đề A)"), copyButton(() => postText(post, 1), "Chép cả bài (tiêu đề B)"));
    body.append(whole);
    const pinned = field("Bình luận ghim (pinned_comment.txt)", pack.pinnedComment, true);
    pinned.classList.add("product-post-pinned");
    const warnings = element("ul", "product-post-warnings");
    warnings.replaceChildren(...pack.warnings.map((warning) => element("li", "", warning)));
    const open = button("Mở thư mục gói", "link", view?.folder ?? "");
    open.addEventListener("click", () => void deps.invoke("open_folder", { path: view?.folder ?? "" }).catch(() => undefined));
    actions.append(open, offline, ai);
    box.replaceChildren(head, tabs, body, pinned, warnings, actions, state, disclosure);
  }

  async function load(): Promise<void> {
    try {
      view = parsePackageView(await deps.invoke<unknown>("product_post_package", { outputDir: deps.outputDir }));
    } catch (error) {
      state.textContent = String(error).slice(0, 300);
    }
    if (!view?.inProject) {
      // A run outside a project has no package ("Tạo dự án từ lần tạo này" comes first).
      host.remove();
      return;
    }
    render();
  }

  async function make(draft?: unknown, message = "Đã tạo lại gói đăng bài."): Promise<void> {
    if (busy) return;
    busy = true;
    state.textContent = draft === undefined ? "Đang tạo gói đăng bài…" : "Đang kiểm tra và lưu bài AI viết…";
    render();
    try {
      view = parsePackageView(await deps.invoke<unknown>("product_post_package_make", { outputDir: deps.outputDir, draft: draft ?? null }));
      state.textContent = message;
    } catch (error) {
      state.textContent = String(error).slice(0, 300);
    } finally {
      busy = false;
      render();
    }
  }

  async function makeWithAi(key: string): Promise<void> {
    if (busy) return;
    const provider = deps.provider();
    const { label, company } = PROVIDERS[provider];
    busy = true;
    state.textContent = `${label} đang viết tiêu đề, mô tả và hashtag cho 3 nền tảng…`;
    render();
    let draft: unknown;
    try {
      draft = await writePostDraft(provider, key, deps.product());
    } catch (error) {
      state.textContent = isKeyError(error) ? `Khóa ${label} không hợp lệ; hãy lưu lại trong “Cài đặt › Tài khoản”.` : `Không viết được bằng AI: ${String(error).slice(0, 160)}`;
      busy = false;
      render();
      return;
    }
    busy = false;
    await make(draft, `Do ${label} viết (đã gửi thông tin sản phẩm tới ${company}). Hãy đọc lại trước khi đăng.`);
  }

  void load();
}
