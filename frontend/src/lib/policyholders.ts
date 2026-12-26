// Demo accounts for the "Signed in as" switcher. In a real product the
// signed-in policyholder comes from login, not from a dropdown.
// Policy details shown here are labels only; the backend reads the real
// policies from Postgres.

export interface Policyholder {
  id: string;
  name: string;
  initials: string;
  policies: { number: string; label: string }[];
}

export const POLICYHOLDERS: Policyholder[] = [
  {
    id: "PH-003",
    name: "Dana Whitfield",
    initials: "DW",
    policies: [{ number: "HOME-3001", label: "Pasadena, CA · HO-5 + earthquake" }],
  },
  {
    id: "PH-001",
    name: "Priya Raman",
    initials: "PR",
    policies: [
      { number: "HOME-2001", label: "Springfield, IL · main home" },
      { number: "HOME-2002", label: "Lake Geneva, WI · second home" },
    ],
  },
  {
    id: "PH-002",
    name: "Sam Okafor",
    initials: "SO",
    policies: [{ number: "HOME-2003", label: "Columbus, OH · lapsed" }],
  },
];

export const SUGGESTED_PROMPTS = [
  "A pipe burst in my kitchen and flooded the floor.",
  "An earthquake cracked my chimney yesterday.",
  "Please contact me by email from now on.",
];
