const copyButton = document.querySelector("#copy-invitation");
const invitation = document.querySelector("#invitation-code");
const feedback = document.querySelector("#copy-status");

if (copyButton && invitation && feedback && navigator.clipboard) {
  copyButton.hidden = false;
  copyButton.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(invitation.textContent);
      feedback.textContent = "Code copied";
    } catch {
      feedback.textContent = "Select and copy the code manually.";
    }
  });
}
