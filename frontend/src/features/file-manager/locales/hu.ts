// Why a bundle import was refused; overlays the shared locale bundle.
export default {
  translation: {
    "api_errors.bundle.replace_loses_rows": "Semmi sem változott. A csere véglegesen törölne olyan adatokat, amelyeket ez az archívum nem tud visszaállítani: {{kinds}}. Importálja inkább az archívumot új projektként.",
    "api_errors.bundle.replace_sealed_tender": "Semmi sem változott. A projektben még fel nem bontott, lepecsételt pályázati csomagok vannak ({{kinds}}), és az archívum soha nem tartalmazza az ajánlataikat. Előbb bontsa fel őket, vagy importálja az archívumot új projektként.",
    "api_errors.bundle.replace_damaged_metadata": "Semmi sem változott. Ezt az archívumot egy korábbi verzió készítette, amely az adatok egy részét nem mentette ({{kinds}}), és a csere törölné azokat. Importálja inkább az archívumot új projektként.",
  },
};
