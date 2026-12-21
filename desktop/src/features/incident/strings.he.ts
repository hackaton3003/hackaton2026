// Hebrew strings for this feature. Re-exported from ../../strings.he.ts.
export const incidentHe = {
  title: "אירועים",
  incidentIn: "אירוע באזור",
  threat: "איום",
  band: { low: "נמוך", mid: "בינוני", high: "גבוה" },
  receivedAt: "התקבל",
  retry: "ניסיון חוזר",
  people: (n: number) => (n === 1 ? "אדם אחד" : `${n} אנשים`),
  maxThreat: (n: number) => `איום מרבי ${n}`,
  span: "טווח זמן",
  handled: "טופל",
  open: "פתיחה",
  openMail: "פתיחת המייל",
  noSummary: "אין סיכום",
  hiddenMails: (n: number) => (n === 1 ? "ועוד מייל אחד ישן יותר" : `ועוד ${n} מיילים ישנים יותר`),
  loadFailed: "לא ניתן לטעון את האירועים",
  explain: "כמה אנשים דיווחו על סכנה באותו אזור בתוך זמן קצר.",
} as const;
