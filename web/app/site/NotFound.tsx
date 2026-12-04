import { Link } from "react-router";

export function NotFound() {
  return (
    <div className="wrap not-found">
      <p className="eyebrow">404</p>
      <h1>This page isn’t here</h1>
      <p className="lede">
        It may have moved. Try the <Link to="/">home page</Link>, the <Link to="/data-dictionary/">data dictionary</Link>{" "}
        or <Link to="/get-the-data/">the downloads</Link>.
      </p>
    </div>
  );
}
