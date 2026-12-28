"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import {
  AuthCard,
  Field,
  FormMessage,
  Section,
  SelectField,
  SubmitButton,
  errorMessage,
  linkClass,
} from "@/components/forms";
import { getSecurityQuestions, register, type RegisterBody, type SecurityQuestion } from "@/lib/api";
import { useAuth } from "@/lib/auth";

const EMPTY: RegisterBody & { confirm_password: string } = {
  policy_number: "",
  last_name: "",
  date_of_birth: "",
  zip_code: "",
  username: "",
  password: "",
  confirm_password: "",
  security_question_1: "",
  security_answer_1: "",
  security_question_2: "",
  security_answer_2: "",
};

const today = () => new Date().toISOString().slice(0, 10);

export default function RegisterPage() {
  const router = useRouter();
  const { state, signIn } = useAuth();
  const [form, setForm] = useState(EMPTY);
  const [questions, setQuestions] = useState<SecurityQuestion[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (state.status === "signedIn") router.replace("/");
  }, [state.status, router]);

  useEffect(() => {
    getSecurityQuestions()
      .then(setQuestions)
      .catch((err) => setError(errorMessage(err)));
  }, []);

  const set = (key: keyof typeof EMPTY) => (e: { target: { value: string } }) =>
    setForm((f) => ({ ...f, [key]: e.target.value }));

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (form.password !== form.confirm_password) {
      setError("The two passwords don't match.");
      return;
    }
    setBusy(true);
    try {
      await signIn(
        await register({
          policy_number: form.policy_number.trim(),
          last_name: form.last_name.trim(),
          date_of_birth: form.date_of_birth,
          zip_code: form.zip_code.trim(),
          username: form.username.trim(),
          password: form.password,
          security_question_1: form.security_question_1,
          security_answer_1: form.security_answer_1,
          security_question_2: form.security_question_2,
          security_answer_2: form.security_answer_2,
        }),
      );
    } catch (err) {
      setError(errorMessage(err));
      window.scrollTo({ top: 0, behavior: "smooth" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthCard
      title="Create your account"
      subtitle="We check these details against your policy, so use them exactly as they appear on your documents."
      footer={
        <>
          Already have an account?{" "}
          <Link href="/login" className={linkClass}>
            Sign in
          </Link>
        </>
      }
    >
      <form onSubmit={submit} className="flex flex-col gap-6">
        {error && <FormMessage kind="error">{error}</FormMessage>}

        <Section title="Your policy">
          <Field id="policy_number" label="Policy number" placeholder="HOME-1234" required
            value={form.policy_number} onChange={set("policy_number")} />
          <Field id="last_name" label="Last name" autoComplete="family-name" required
            value={form.last_name} onChange={set("last_name")} />
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field id="date_of_birth" label="Date of birth" type="date" max={today()} autoComplete="bday" required
              value={form.date_of_birth} onChange={set("date_of_birth")} />
            <Field id="zip_code" label="Property ZIP code" inputMode="numeric" pattern="\d{5}(-\d{4})?"
              title="5-digit ZIP code" autoComplete="postal-code" required
              value={form.zip_code} onChange={set("zip_code")} />
          </div>
        </Section>

        <Section title="Your login">
          <Field id="username" label="Username" autoComplete="username" required
            minLength={3} maxLength={32} pattern="[A-Za-z0-9._\-]+"
            hint="3–32 letters, numbers, dots, dashes or underscores."
            value={form.username} onChange={set("username")} />
          <Field id="password" label="Password" type="password" autoComplete="new-password" required
            minLength={8} maxLength={128} hint="At least 8 characters."
            value={form.password} onChange={set("password")} />
          <Field id="confirm_password" label="Confirm password" type="password" autoComplete="new-password" required
            value={form.confirm_password} onChange={set("confirm_password")} />
        </Section>

        <Section title="Security questions">
          <p className="-mt-2 text-xs text-zinc-500 dark:text-zinc-400">
            If you forget your password, you&apos;ll answer these along with your last name and date of birth.
            Answers ignore capital letters.
          </p>
          {([1, 2] as const).map((n) => {
            const q = `security_question_${n}` as const;
            const a = `security_answer_${n}` as const;
            const other = n === 1 ? form.security_question_2 : form.security_question_1;
            return (
              <div key={n} className="flex flex-col gap-3">
                <SelectField id={q} label={`Question ${n}`} required value={form[q]} onChange={set(q)}>
                  <option value="" disabled>
                    {questions.length ? "Choose a question" : "Loading…"}
                  </option>
                  {questions
                    .filter((x) => x.id !== other)
                    .map((x) => (
                      <option key={x.id} value={x.id}>
                        {x.text}
                      </option>
                    ))}
                </SelectField>
                <Field id={a} label={`Answer ${n}`} autoComplete="off" required maxLength={100}
                  value={form[a]} onChange={set(a)} />
              </div>
            );
          })}
        </Section>

        <SubmitButton busy={busy}>Create account</SubmitButton>
      </form>
    </AuthCard>
  );
}
