// Confort seulement : la page fonctionne aussi sans JavaScript.
const formulaire = document.getElementById("poser");
const question = document.getElementById("question");
const messages = document.getElementById("messages");

messages.scrollTop = messages.scrollHeight;
question.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    formulaire.requestSubmit();
  }
});
formulaire.addEventListener("submit", () => {
  const bulle = document.createElement("div");
  bulle.className = "bulle moi";
  bulle.textContent = question.value;
  const attente = document.createElement("div");
  attente.className = "bulle attente";
  attente.setAttribute("role", "status");
  attente.textContent = "Recherche dans la base…";
  messages.append(bulle, attente);
  messages.scrollTop = messages.scrollHeight;
  const bouton = formulaire.querySelector("button");
  bouton.disabled = true;
});
// Retour arrière du navigateur : le bouton doit resservir.
window.addEventListener("pageshow", () => { formulaire.querySelector("button").disabled = false; });
