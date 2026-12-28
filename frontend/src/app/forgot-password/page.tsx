"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import { AuthCard, Field, FormMessage, Section, SubmitButton, errorMessage, linkClass } from "@/components/forms";
import { getResetQuestions, resetPassword, type SecurityQuestion } from "@/lib/api";
import { useAuth } from "@/lib/auth";

const EMPTY = {
  last_name: "",
  date_of_birth: "",
  security_answer_1: "",
  security_answer_2: "",
  new_password: "",
  confirm_password: "",
};

// Step 1: username -> your two security questions.
// Step 2: last name, date of birth, both answers and a new password.
export default function ForgotPasswordPage() {
  const router = useRouter();
  const { state } = useAuth();
  const [username, setUsername] = useState("");
  const [questions, setQuestions] = useState<SecurityQuestion[] | null>(null);
  const [form, setForm] = useState(EMPTY);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  useEffect(() => {
    if (state.status === "signedIn") router.replace("/");
  }, [state.status, router]);

  const set = (key: keyof typeof EMPTY) => (e: { target: { value: string } }) =>
    setForm((f) => ({ ...f, [key]: e.target.value }));

  async function findQuestions(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setQuestions(await getResetQuestions(username.trim()));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (form.new_password !== form.confirm_password) {
      setError("The two passwords don't match.");
      return;
    }
    setBusy(true);
    try {
      const { message } = await resetPassword({
        username: username.trim(),
        last_name: form.last_name.trim(),
        date_of_birth: form.date_of_birth,
        security_answer_1: form.security_answer_1,
        security_answer_2: form.security_answer_2,
        new_password: form.new_password,
      });
      setDone(message);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const footer = (
    <Link href="/login" className={linkClass}>
      Back to sign in
    </Link>
  );

  if (done) {
    return (
      <AuthCard title="Password changed" footer={footer}>
        <div className="flex flex-col gap-4">
          <FormMessage kind="success">{done}</FormMessage>
          <Link
            href="/login"
            className="w-full rounded-xl bg-blue-600 px-4 py-2.5 text-center text-sm font-semibold text-white shadow-sm transition hover:bg-blue-700"
          >
            Sign in
          </Link>
        </div>
      </AuthCard>
    );
  }

  if (!questions) {
    return (
      <AuthCard title="Forgot your password?" subtitle="Enter your username to see your security questions." footer={footer}>
        <form onSubmit={findQuestions} className="flex flex-col gap-4">
          {error && <FormMessage kind="error">{error}</FormMessage>}
          <Field id="username" label="Username" autoComplete="username" required
            value={username} onChange={(e) => setUsername(e.target.value)} />
          <SubmitButton busy={busy}>Continue</SubmitButton>
        </form>
      </AuthCard>
    );
  }

  return (
    <AuthCard
      title="Reset your password"
      subtitle={`For username "${username.trim()}". All details must match what you gave when you signed up.`}
      footer={footer}
    >
      <form onSubmit={submit} className="flex flex-col gap-6">
        {error && <FormMessage kind="error">{error}</FormMessage>}

        <Section title="Confirm it's you">
          <Field id="last_name" label="Last name" autoComplete="family-name" required
            value={form.last_name} onChange={set("last_name")} />
          <Field id="date_of_birth" label="Date of birth" type="date" autoComplete="bday" required
            value={form.date_of_birth} onChange={set("date_of_birth")} />
          {questions.map((q, i) => {
            const key = i === 0 ? "security_answer_1" : "security_answer_2";
            return (
              <Field key={q.id} id={key} label={q.text} autoComplete="off" required maxLength={100}
                value={form[key]} onChange={set(key)} />
            );
          })}
        </Section>

        <Section title="New password">
          <Field id="new_password" label="New password" type="password" autoComplete="new-password" required
            minLength={8} maxLength={128} hint="At least 8 characters."
            value={form.new_password} onChange={set("new_password")} />
          <Field id="confirm_password" label="Confirm new password" type="password" autoComplete="new-password" required
            value={form.confirm_password} onChange={set("confirm_password")} />
        </Section>

        <SubmitButton busy={busy}>Change password</SubmitButton>
        <button
          type="button"
          onClick={() => {
            setQuestions(null);
            setForm(EMPTY);
            setError(null);
          }}
          className="-mt-3 text-sm text-zinc-500 hover:underline dark:text-zinc-400"
        >
          Use a different username
        </button>
      </form>
    </AuthCard>
  );
}
