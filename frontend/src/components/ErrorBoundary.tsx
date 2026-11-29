import { Component, type ErrorInfo, type ReactNode } from "react";

export interface ErrorBoundaryProps {
  children: ReactNode;
  resetKey?: string | number;
  title?: string;
  backHref?: string;
  backLabel?: string;
}

interface ErrorBoundaryState {
  error: Error | null;
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, errorInfo: ErrorInfo): void {
    console.error("ErrorBoundary caught render error:", error, errorInfo);
  }

  componentDidUpdate(prevProps: ErrorBoundaryProps): void {
    if (this.state.error !== null && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ error: null });
    }
  }

  private readonly handleReset = (): void => {
    this.setState({ error: null });
  };

  render(): ReactNode {
    if (this.state.error === null) {
      return this.props.children;
    }

    const heading = this.props.title ?? "Something went wrong";
    const message =
      this.state.error.message.trim() !== ""
        ? this.state.error.message
        : "An unexpected rendering error occurred.";

    return (
      <section className="error-boundary-panel" role="alert">
        <h2>{heading}</h2>
        <p className="error-boundary-message">{message}</p>
        <div className="error-boundary-actions">
          <button type="button" className="btn btn-secondary" onClick={this.handleReset}>
            Try Again
          </button>
          {this.props.backHref !== undefined && (
            <a href={this.props.backHref} className="btn btn-primary">
              {this.props.backLabel ?? "Back to Catalog"}
            </a>
          )}
        </div>
      </section>
    );
  }
}
