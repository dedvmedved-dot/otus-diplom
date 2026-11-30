package main

import (
	"errors"
	"strings"
	"testing"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// TestClassifyRefusal proves the stand distinguishes an EXPECTED issuance
// refusal (client-error gRPC code) from a TRANSPORT failure and from an
// unexpected success. Only an expected refusal may count as a negative-case
// PASS; a transport outage must never masquerade as a verified refusal.
func TestClassifyRefusal(t *testing.T) {
	tests := []struct {
		name       string
		err        error
		wantRefuse bool
		wantNote   string
	}{
		{
			name:       "expected refusal InvalidArgument",
			err:        status.Error(codes.InvalidArgument, "workflow_ref claim missing"),
			wantRefuse: true,
			wantNote:   "expected refusal",
		},
		{
			name:       "expected refusal Unauthenticated",
			err:        status.Error(codes.Unauthenticated, "bad signature"),
			wantRefuse: true,
			wantNote:   "expected refusal",
		},
		{
			name:       "transport Unavailable is NOT a refusal",
			err:        status.Error(codes.Unavailable, "connection refused"),
			wantRefuse: false,
			wantNote:   "transport/server failure",
		},
		{
			name:       "transport DeadlineExceeded is NOT a refusal",
			err:        status.Error(codes.DeadlineExceeded, "context deadline exceeded"),
			wantRefuse: false,
			wantNote:   "transport/server failure",
		},
		{
			name:       "non-gRPC error is NOT a refusal",
			err:        errors.New("dial tcp: connect: connection refused"),
			wantRefuse: false,
			wantNote:   "transport/other error",
		},
		{
			name:       "nil error (unexpected success) is NOT a refusal",
			err:        nil,
			wantRefuse: false,
			wantNote:   "issuance unexpectedly SUCCEEDED",
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			refused, note := classifyRefusal(tt.err)
			if refused != tt.wantRefuse {
				t.Errorf("classifyRefusal(%v) = refused %v, want %v (note=%q)", tt.err, refused, tt.wantRefuse, note)
			}
			if !strings.Contains(note, tt.wantNote) {
				t.Errorf("classifyRefusal(%v) note = %q, want it to contain %q", tt.err, note, tt.wantNote)
			}
		})
	}
}
