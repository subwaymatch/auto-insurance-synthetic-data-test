import type { Config } from "@react-router/dev/config";

export default {
  // Pages are rendered on the Worker, so every page is plain HTML on first load.
  ssr: true,
} satisfies Config;
