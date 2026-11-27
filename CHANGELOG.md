# Changelog

- 2026-11-27 **1.0.0**
    - Open WebUI from its latest release, with LiteLLM as the only model backend, as one container without shell or package manager, running as an unprivileged user without capabilities, with all its state in one volume
    - Users sign in through the e-mail and name headers of Authentik and get the role `user` without waiting for an administrator; they see a model once an administrator granted it, or every model when the operator switches the access control of the models off
    - The sign-up with a password stays closed
    - The key of LiteLLM comes as a Docker secret: the container configuration and the stack show only its path, the database never holds it, and a changed key or address takes effect at the next start
    - The sessions survive a new container
    - The models are part of the image, so the service starts and chats without internet access and sends no telemetry
    - Published for amd64 and arm64 under one tag, built, tested and published automatically on every change and after every new release of Open WebUI
