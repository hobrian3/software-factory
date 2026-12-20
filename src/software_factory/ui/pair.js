const input = document.querySelector("input"),
  button = document.querySelector("button"),
  message = document.querySelector("[role=alert]");
addEventListener("pagehide", () => (input.value = ""));
document.querySelector("form").onsubmit = async (event) => {
  event.preventDefault();
  if (button.disabled) return;
  button.disabled = true;
  message.textContent = "";
  try {
    const pending = fetch("/pair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input.value),
      signal: AbortSignal.timeout(8000),
    });
    input.value = "";
    const response = await pending;
    if (response.ok) return location.replace("/");
    message.textContent =
      response.status === 429
        ? "Too many attempts. Wait a minute before trying again."
        : "Code invalid or expired. Request a fresh code with pair.";
  } catch {
    message.textContent = "Connection lost. Check the viewer and try again.";
  } finally {
    button.disabled = false;
    input.focus();
  }
};
