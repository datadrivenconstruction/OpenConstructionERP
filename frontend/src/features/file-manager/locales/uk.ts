// Why a bundle import was refused; overlays the shared locale bundle.
export default {
  translation: {
    "api_errors.bundle.replace_loses_rows": "Нічого не змінено. Заміна безповоротно видалила б дані, які цей архів не може відновити: {{kinds}}. Імпортуйте архів як новий проєкт.",
    "api_errors.bundle.replace_sealed_tender": "Нічого не змінено. У проєкті є запечатані тендерні пакети, які ще не розкрито ({{kinds}}), а архів ніколи не містить пропозицій за ними. Спочатку розкрийте їх або імпортуйте архів як новий проєкт.",
    "api_errors.bundle.replace_damaged_metadata": "Нічого не змінено. Архів створено давнішою версією, яка не зберігала частину даних ({{kinds}}), і заміна стерла б їх. Імпортуйте архів як новий проєкт.",
  },
};
