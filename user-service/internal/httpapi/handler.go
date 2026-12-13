package httpapi

import (
	"net/http"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/app"
)

type Handler struct {
	*app.Modules
	SecureCookie bool
	TrustedProxy string
}

func (h *Handler) Ready(w http.ResponseWriter, r *http.Request) {
	if err := h.Ping(r.Context()); err != nil {
		writeError(w, err)
		return
	}
	respond(w, http.StatusOK, OKResponse{OK: true})
}
