package domain

// Kind classifies business failures independently of their transport
type Kind string

const (
	Unauthenticated Kind = "unauthenticated"
	Forbidden       Kind = "forbidden"
	InvalidInput    Kind = "invalid_input"
	Conflict        Kind = "conflict"
	Unavailable     Kind = "unavailable"
	RateLimit       Kind = "rate_limit"
)

func (k Kind) Error() string { return string(k) }

// Error carries a stable public code. Its text never contains input or diagnostics
// Define these values once and treat them as immutable
type Error struct {
	Kind Kind
	Code string
}

func (e *Error) Error() string { return e.Code }
func (e *Error) Unwrap() error { return e.Kind }

var (
	ErrForbidden   = &Error{Kind: Forbidden, Code: "permission_denied"}
	ErrInvalid     = &Error{Kind: InvalidInput, Code: "invalid_request"}
	ErrConflict    = &Error{Kind: Conflict, Code: "operation_conflict"}
	ErrUnavailable = &Error{Kind: Unavailable, Code: "identity_unavailable"}
)
