// Hebrew strings for this feature. Re-exported from ../../strings.he.ts.
export const areaHe = {
  editor: {
    title: "אזורים",
    hint: "שם לכל אזור וכינויים בעברית, באנגלית ובערבית. מייל שמזכיר כינוי משויך לאזור. מייל שלא מזכיר אזור משויך לאזור הנוכחי של השולח. אחרי שינוי שם, השם הקודם כבר לא נחשב כינוי.",
    newPlaceholder: "שם אזור חדש",
    addArea: "הוספת אזור",
    empty: "עדיין אין אזורים",
    exists: "כבר קיים",
    saving: "שומר…",
    aliasPlaceholder: "כינוי נוסף",
    addAlias: "הוספת כינוי",
    addAliasFor: (name: string) => `כינוי נוסף ל${name}`,
    aliasesLabel: (name: string) => `כינויים של ${name}`,
    removeAlias: (alias: string) => `הסרת הכינוי ${alias}`,
    nameIsAlias: "(השם עצמו, תמיד נחשב כינוי)",
    rename: (name: string) => `שינוי השם של ${name}`,
    nameLabel: "שם האזור",
    remove: (name: string) => `מחיקת האזור ${name}`,
    confirmRemoveBefore: "למחוק את",
    confirmRemoveHint: "אנשים שזה האזור הנוכחי שלהם יישארו בלי אזור.",
    confirmYes: "מחיקה",
  },
} as const;
