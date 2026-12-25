// Sends the website's emails from your own Gmail account, free. Steps: docs/deployment.md, "Email".
// Paste the same long key here and in GMAIL_SCRIPT_KEY. Only requests that know it can send.
const KEY = 'PASTE-YOUR-KEY-HERE';

function doPost(e) {
  const mail = JSON.parse(e.postData.contents);
  if (KEY.length < 32 || mail.key !== KEY) return ContentService.createTextOutput('wrong key');
  MailApp.sendEmail({ to: mail.to, subject: mail.subject, body: mail.body, name: mail.name });
  return ContentService.createTextOutput('sent');
}
