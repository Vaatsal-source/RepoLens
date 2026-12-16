import AuthForm from "../../src/components/AuthForm";

export const metadata = { title: "Sign in · RepoLens" };

export default function LoginPage() {
  return <AuthForm mode="login" />;
}
