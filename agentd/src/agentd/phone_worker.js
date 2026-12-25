// Runs only where the browser trusts the certificate, which is through Tailscale.
self.addEventListener("push", event => event.waitUntil(
    self.registration.showNotification("An agent asks you something", {
        body: "It waits for your answer.", icon: "/icon.svg", tag: "question", renotify: true,
    })));
self.addEventListener("notificationclick", event => {
    event.notification.close();
    event.waitUntil(self.clients.matchAll({type: "window"}).then(open => open[0] ? open[0].focus() : self.clients.openWindow("/")));
});
