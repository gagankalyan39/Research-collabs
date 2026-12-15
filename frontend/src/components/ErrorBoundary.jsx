import React from "react";

export class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, errorMessage: "" };
  }

  static getDerivedStateFromError(error) {
    return {
      hasError: true,
      errorMessage: error?.message || "Unexpected rendering error.",
    };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div
          style={{
            minHeight: this.props.compact ? "auto" : "100vh",
            background: "#09090b",
            color: "#f4f4f5",
            display: "grid",
            placeItems: "center",
            padding: 24,
          }}
        >
          <div className="card" style={{ maxWidth: 460, width: "100%" }}>
            <h3 style={{ marginTop: 0 }}>Something went wrong</h3>
            <p className="page-sub" style={{ marginBottom: 14 }}>
              {this.state.errorMessage}
            </p>
            <div style={{ display: "flex", gap: 8 }}>
              <button
                type="button"
                className="btn-primary"
                onClick={() => {
                  this.setState({ hasError: false, errorMessage: "" });
                  this.props.onReset?.();
                }}
              >
                Recover View
              </button>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => window.location.reload()}
              >
                Reload Page
              </button>
            </div>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
