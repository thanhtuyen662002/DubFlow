/**
 * The local-storage keys a settings profile holds (ADR-0061, Issue #1044): one project's or channel's own choices.
 * Every other key (API keys live in Credential Manager anyway, the machine's CPU and performance choices, the queue,
 * recent files, display names, caches, panel layout) is shared by every profile.
 * engine/dubflow/mcp/profiles.py describes the same keys for MCP; tests/docu/test_mcp_profiles.py keeps the two lists equal.
 */
export const PROFILE_KEYS: readonly string[] = [
  "dubflow.defaults.v2",
  "dubflow.defaults.v1",
  "dubflow.rememberDefaults.v1",
  "dubflow.autoStart.v1",
  "dubflow.outputRoot.v1",
  "dubflow.downloadDir.v1",
  "dubflow.subtitleStyle.v1",
  "dubflow.coverStyle.v1",
  "dubflow.aiProvider.v1",
  "dubflow.aiOptions.v1",
  "dubflow.aiContext.v1",
  "dubflow.translationPrefs.v1",
  "dubflow.glossaries.v1",
  "dubflow.vibiVoice.v1",
  "dubflow.edit.loudness",
  "dubflow.edit.motion.v1",
  "dubflow.discoverYoutubeFilter.v1",
  "dubflow.discoverAutoZh.v1",
  "dubflow.product.backgrounds.v1",
  "dubflow.audioFolder.v1",
  "dubflow.accent.v1",
];

const KEYS = new Set(PROFILE_KEYS);

export function isProfileKey(key: string): boolean {
  return KEYS.has(key);
}
