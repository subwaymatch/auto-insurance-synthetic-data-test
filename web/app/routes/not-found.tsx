import { data } from "react-router";

// Any address the site does not have. Throwing here renders the site layout's 404 page with a 404 status.
export function loader() {
  throw data(null, { status: 404 });
}

export default function NotFoundRoute() {
  return null;
}
