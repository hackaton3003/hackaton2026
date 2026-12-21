// Hebrew strings for this feature. Re-exported from ../../strings.he.ts.
export const incidentHe = {
  title: "אירועים",
  incidentIn: "אירוע באזור",
  threat: "איום",
  retry: "ניסיון חוזר",
  people: (n: number) => (n === 1 ? "אדם אחד" : `${n} אנשים`),
  maxThreat: (n: number) => `איום מרבי ${n}`,
  mails: (n: number) => (n === 1 ? "מייל אחד" : `${n} מיילים`),
  span: "טווח זמן",
  handled: "טופל",
  open: "פתיחת המייל",
  noSummary: "אין סיכום",
  loadFailed: "לא ניתן לטעון את האירועים",
  explain: "כמה אנשים דיווחו על סכנה באותו אזור בתוך זמן קצר.",
} as const;
