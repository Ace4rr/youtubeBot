const SECRET_TOKEN = 'CHANGE_ME_TO_RANDOM_SECRET';
const SHEET_GID = 0;
const HEADER_ROW = 7;
const DEFAULT_STATUS = 'К просмотру';

function jsonResponse(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function getTargetSheet(ss) {
  const sheets = ss.getSheets();
  for (let i = 0; i < sheets.length; i += 1) {
    if (sheets[i].getSheetId() === SHEET_GID) {
      return sheets[i];
    }
  }
  return sheets[0];
}

function extractYoutubeId(url) {
  const match = String(url || '').match(
    /(?:youtube\.com\/(?:watch\?(?:[^\s]*&)?v=|shorts\/|live\/|embed\/)|youtu\.be\/)([A-Za-z0-9_-]{11})/i
  );
  return match ? match[1] : '';
}

function escapeSheetText(value) {
  const text = String(value || '').trim();
  if (!text) {
    return '';
  }
  if (/^[=+\-@]/.test(text)) {
    return "'" + text;
  }
  return text;
}

function doGet() {
  return jsonResponse({ ok: true, service: 'filmbot-sheets' });
}

function doPost(e) {
  let payload;
  try {
    const raw = e && e.postData && e.postData.contents ? e.postData.contents : '';
    payload = JSON.parse(raw);
  } catch (err) {
    return jsonResponse({ ok: false, error: 'invalid_json' });
  }

  if (!SECRET_TOKEN || SECRET_TOKEN === 'CHANGE_ME_TO_RANDOM_SECRET') {
    return jsonResponse({ ok: false, error: 'secret_not_configured' });
  }
  if (String((payload && payload.secret) || '') !== SECRET_TOKEN) {
    return jsonResponse({ ok: false, error: 'unauthorized' });
  }

  const title = String(payload.title || '').trim();
  const url = String(payload.url || '').trim();
  const note = String(payload.note || '').trim();
  const status = String(payload.status || DEFAULT_STATUS).trim() || DEFAULT_STATUS;
  const ytId = String(payload.yt_id || '').trim() || extractYoutubeId(url);

  if (!title || !url) {
    return jsonResponse({ ok: false, error: 'missing_title_or_url' });
  }

  const lock = LockService.getScriptLock();
  lock.waitLock(15000);
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const sheet = getTargetSheet(ss);
    const startRow = HEADER_ROW + 1;
    const maxRows = Math.max(sheet.getMaxRows(), startRow);
    const numRows = maxRows - startRow + 1;

    const values = sheet.getRange(startRow, 3, numRows, 2).getValues();
    let lastFilledRow = HEADER_ROW;

    for (let i = 0; i < values.length; i += 1) {
      const r = startRow + i;
      const existingTitle = String(values[i][0] || '').trim();
      const existingUrl = String(values[i][1] || '').trim();
      if (existingTitle || existingUrl) {
        lastFilledRow = r;
      }
      if (
        (existingUrl && existingUrl === url) ||
        (ytId && existingUrl && extractYoutubeId(existingUrl) === ytId)
      ) {
        return jsonResponse({ ok: true, status: 'duplicate', row: r });
      }
    }

    const targetRow = lastFilledRow + 1;
    if (targetRow > sheet.getMaxRows()) {
      sheet.insertRowAfter(sheet.getMaxRows());
    }

    if (targetRow > startRow && sheet.getRange(targetRow, 6).getDataValidation() === null) {
      const prevRow = targetRow - 1;
      sheet
        .getRange(prevRow, 2, 1, 10)
        .copyTo(sheet.getRange(targetRow, 2, 1, 10), SpreadsheetApp.CopyPasteType.PASTE_FORMAT, false);

      const validationCols = [6, 8, 9];
      for (let c = 0; c < validationCols.length; c += 1) {
        const col = validationCols[c];
        sheet
          .getRange(prevRow, col)
          .copyTo(sheet.getRange(targetRow, col), SpreadsheetApp.CopyPasteType.PASTE_DATA_VALIDATION, false);
      }

      const formulaCols = [2, 10];
      for (let c = 0; c < formulaCols.length; c += 1) {
        const col = formulaCols[c];
        if (sheet.getRange(prevRow, col).getFormula()) {
          sheet
            .getRange(prevRow, col)
            .copyTo(sheet.getRange(targetRow, col), SpreadsheetApp.CopyPasteType.PASTE_FORMULA, false);
        }
      }
    }

    if (!sheet.getRange(targetRow, 2).getFormula()) {
      let nextNum = targetRow - HEADER_ROW;
      if (targetRow > startRow) {
        const prevVal = Number(sheet.getRange(targetRow - 1, 2).getValue());
        if (!isNaN(prevVal) && prevVal > 0) {
          nextNum = prevVal + 1;
        }
      }
      sheet.getRange(targetRow, 2).setValue(nextNum);
    }

    sheet.getRange(targetRow, 3).setValue(escapeSheetText(title));
    sheet.getRange(targetRow, 4).setValue(url);
    sheet.getRange(targetRow, 6).setValue(status);

    const dateStr =
      String(payload.date || '').trim() ||
      Utilities.formatDate(new Date(), ss.getSpreadsheetTimeZone(), 'yyyy-MM-dd');
    sheet.getRange(targetRow, 7).setValue(dateStr);

    if (note) {
      sheet.getRange(targetRow, 11).setValue(escapeSheetText(note));
    }

    return jsonResponse({ ok: true, status: 'added', row: targetRow });
  } finally {
    lock.releaseLock();
  }
}
