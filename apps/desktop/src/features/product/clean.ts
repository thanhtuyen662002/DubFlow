/**
 * "Làm sạch hình" on the Bán hàng page (#1110): the engine (`engine/dubflow/product/clean.py`) covers the text and logos
 * of each clip segment in the profile's cover style, or shows a clean window of the media area's shape. Off sends
 * nothing new, so the render is exactly the one before. Photos are covered only when chosen one by one.
 */
import { describeCoverStyle, type CoverStyle } from "../edit/cover.ts";
import { isImage, type MediaItem, type Template } from "./model.ts";

export type CleanMode = "off" | "cover" | "crop";
export type CleanFootage = { mode: "cover" | "crop"; coverStyle: CoverStyle; photos: number[] };

export const CLEAN_MODES: ReadonlyArray<{ id: CleanMode; label: string }> = [
  { id: "off", label: "Tắt" },
  { id: "cover", label: "Tự động che chữ & logo" },
  { id: "crop", label: "Cắt khung sạch" },
];
/** clean.py ZMAX: a clean window is at most this much closer than the usual centre crop. */
export const CROP_ZOOM = 1.3;

export function isCleanMode(value: unknown): value is CleanMode {
  return CLEAN_MODES.some((mode) => mode.id === value);
}

/** The option's line under the select, for the template the video uses. */
export function cleanHint(mode: CleanMode, template: Template, style: CoverStyle): string {
  if (mode === "off") return "Giữ nguyên hình của clip, không dò chữ.";
  const cover = `che bằng ${describeCoverStyle(style)} (kiểu che của hồ sơ, đổi trong Chỉnh sửa → Che)`;
  if (mode === "cover") return `Dò chữ và logo trên phần clip mỗi đoạn dùng rồi ${cover}. Ảnh chỉ được che khi bạn bật “Che chữ” trên ảnh đó.`;
  const shape = template === "toan-man-hinh" ? "9:16" : "của vùng hình 1080×1200";
  return `Mỗi đoạn clip lấy khung ${shape} không có chữ, logo hay viền đen, phóng tối đa ${String(CROP_ZOOM).replace(".", ",")} lần; `
    + `đoạn không cắt được thì ${cover}. Ảnh chỉ được che khi bạn bật “Che chữ” trên ảnh đó.`;
}

/** What the render request carries: null when off (or for "Chỉ chữ", which shows no footage). */
export function cleanRequest(mode: CleanMode, template: Template, media: readonly MediaItem[], style: CoverStyle): CleanFootage | null {
  if (mode === "off" || template === "chi-chu") return null;
  // the photos' places among the visuals sent (the ticked items, in order)
  const photos = media.filter((item) => item.video).flatMap((item, index) => (isImage(item.path) && item.clean ? [index] : []));
  return { mode, coverStyle: style, photos };
}
