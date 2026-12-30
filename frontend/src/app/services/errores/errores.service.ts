import { ErrorHandler, Injectable, PLATFORM_ID, inject } from '@angular/core';
import { HttpBackend, HttpClient, HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { isPlatformBrowser } from '@angular/common';
import { catchError, throwError } from 'rxjs';
import { environment } from '../../../environments/environment';

interface ErrorReport {
  accion: string;          // "POST /opiniones" or "JavaScript"
  estado: number | null;
  detalle: string;
}

/** Tells the backend about failures it can't see; it emails them to the developer. */
@Injectable({ providedIn: 'root' })
export class ErroresService {
  // HttpBackend skips the interceptors, so a failed report never reports itself.
  private readonly http = new HttpClient(inject(HttpBackend));
  private readonly isBrowser = isPlatformBrowser(inject(PLATFORM_ID));

  reportar(report: ErrorReport): void {
    if (!this.isBrowser) return;
    this.http.post(`${environment.apiUrl}/errores`, {
      accion:  report.accion.slice(0, 300),
      estado:  report.estado,
      detalle: report.detalle.slice(0, 3000),
      pagina:  location.pathname.slice(0, 300),
    }).subscribe({ error: () => undefined });
  }
}

/** Normal answers (login, conflict, too many attempts), and 500, which the backend already emails. */
const NO_REPORTAR = new Set([401, 403, 409, 429, 500]);

/** Explains the failure without the values the patient typed. */
function detalle(err: HttpErrorResponse): string {
  if (err.status === 0) return 'Sin respuesta del servidor (caído, sin conexión o bloqueado por CORS)';
  const d: unknown = err.error?.detail;
  if (Array.isArray(d)) return d.map(e => `${e.loc?.join('.')}: ${e.msg}`).join('\n');
  return typeof d === 'string' ? d : err.statusText;
}

export const erroresInterceptor: HttpInterceptorFn = (req, next) => {
  const errores = inject(ErroresService);
  return next(req).pipe(
    catchError((err: unknown) => {
      if (
        err instanceof HttpErrorResponse &&
        req.url.startsWith(environment.apiUrl) &&
        !NO_REPORTAR.has(err.status)
      ) {
        const path = req.url.slice(environment.apiUrl.length);
        errores.reportar({ accion: `${req.method} ${path}`, estado: err.status, detalle: detalle(err) });
      }
      return throwError(() => err);
    })
  );
};

/** Reports page crashes. Failed requests are already covered by the interceptor. */
@Injectable()
export class AppErrorHandler extends ErrorHandler {
  private readonly errores = inject(ErroresService);

  override handleError(error: unknown): void {
    super.handleError(error);
    if (error instanceof HttpErrorResponse) return;
    const texto = error instanceof Error ? (error.stack ?? error.message) : String(error);
    this.errores.reportar({ accion: 'JavaScript', estado: null, detalle: texto });
  }
}
