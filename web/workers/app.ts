import { createRequestHandler } from "react-router";
import { handleApi } from "./api";

const requestHandler = createRequestHandler(
  () => import("virtual:react-router/server-build"),
  import.meta.env.MODE,
);

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname.startsWith("/api/")) return handleApi(request, env);
    return requestHandler(request);
  },
} satisfies ExportedHandler<Env>;
