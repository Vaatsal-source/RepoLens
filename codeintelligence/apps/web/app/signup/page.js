import AuthForm from "../../src/components/AuthForm";

export const metadata = { title: "Create your account · RepoLens" };

export default function SignupPage() {
  return <AuthForm mode="signup" />;
}
