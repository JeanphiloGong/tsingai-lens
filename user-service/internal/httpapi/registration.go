package httpapi

import (
	"net/http"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/challenge"
)

type SendEmailCodeRequest struct {
	Email   string `json:"email"`
	Purpose string `json:"purpose"`
}

type EmailChallengeResponse struct {
	ChallengeID string `json:"challenge_id"`
	ExpiresIn   int    `json:"expires_in"`
	RetryAfter  int    `json:"retry_after"`
}

type RegisterRequest struct {
	ChallengeID      string `json:"challenge_id"`
	Email            string `json:"email"`
	VerificationCode string `json:"code"`
	Password         string `json:"password"`
	DisplayName      string `json:"display_name"`
}

type ResetPasswordRequest struct {
	ChallengeID      string `json:"challenge_id"`
	Email            string `json:"email"`
	VerificationCode string `json:"code"`
	Password         string `json:"password"`
}

func (h *Handler) SendEmailCode(w http.ResponseWriter, r *http.Request) {
	var input SendEmailCodeRequest
	if !decode(w, r, &input) {
		return
	}
	challengeID, err := h.Auth.IssueEmailChallenge(r.Context(), input.Email, input.Purpose, clientIP(r, h.TrustedProxy))
	if err != nil {
		writeError(w, err)
		return
	}
	respond(w, 202, EmailChallengeResponse{ChallengeID: challengeID, ExpiresIn: 600, RetryAfter: 60})
}

func (h *Handler) Register(w http.ResponseWriter, r *http.Request) {
	var input RegisterRequest
	if !decode(w, r, &input) {
		return
	}
	proof := challenge.Proof{ID: input.ChallengeID, Email: input.Email, Code: input.VerificationCode, ClientIP: clientIP(r, h.TrustedProxy)}
	user, err := h.Auth.Register(r.Context(), proof, input.Password, input.DisplayName)
	if err != nil {
		writeError(w, err)
		return
	}
	respond(w, 201, UserResponse{
		UserID:      user.ID,
		Email:       user.Email,
		DisplayName: user.Name,
	})
}

func (h *Handler) ResetPassword(w http.ResponseWriter, r *http.Request) {
	var input ResetPasswordRequest
	if !decode(w, r, &input) {
		return
	}
	proof := challenge.Proof{ID: input.ChallengeID, Email: input.Email, Code: input.VerificationCode, ClientIP: clientIP(r, h.TrustedProxy)}
	err := h.Auth.ResetPassword(r.Context(), proof, input.Password)
	if err != nil {
		writeError(w, err)
		return
	}
	respond(w, 200, OKResponse{OK: true})
}
