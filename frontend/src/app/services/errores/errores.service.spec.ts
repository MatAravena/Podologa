import { ErrorHandler, PLATFORM_ID } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { HttpClient, HttpErrorResponse, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { vi } from 'vitest';

import { appConfig } from '../../config';
import { AppErrorHandler, ErroresService, erroresInterceptor } from './errores.service';
import { environment } from '../../../environments/environment';

const api = environment.apiUrl;

describe('Error reporting', () => {
  let http: HttpClient;
  let mock: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withInterceptors([erroresInterceptor])),
        provideHttpClientTesting(),
        { provide: ErrorHandler, useClass: AppErrorHandler },
      ],
    });
    http = TestBed.inject(HttpClient);
    mock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => mock.verify());

  function fail(status: number, body: object | null = null): number | undefined {
    let seen: number | undefined;
    http.post(`${api}/citas`, {}).subscribe({ error: (e: HttpErrorResponse) => (seen = e.status) });
    mock.expectOne(`${api}/citas`).flush(body, { status, statusText: 'x' });
    return seen;
  }

  it('reports an unexpected failure and still passes the error on', () => {
    expect(fail(404, { detail: 'Not Found' })).toBe(404);
    const report = mock.expectOne(`${api}/errores`);
    expect(report.request.body).toMatchObject({ accion: 'POST /citas', estado: 404, detalle: 'Not Found' });
    report.flush(null);
  });

  it('describes validation errors without the values typed', () => {
    fail(422, { detail: [{ loc: ['body', 'email'], msg: 'invalid', input: 'privado@x' }] });
    const report = mock.expectOne(`${api}/errores`);
    expect(report.request.body.detalle).toBe('body.email: invalid');
    report.flush(null);
  });

  it('explains a server that does not answer', () => {
    http.get(`${api}/servicios`).subscribe({ error: () => undefined });
    mock.expectOne(`${api}/servicios`).error(new ProgressEvent('error'));
    const report = mock.expectOne(`${api}/errores`);
    expect(report.request.body).toMatchObject({ accion: 'GET /servicios', estado: 0 });
    expect(report.request.body.detalle).toContain('Sin respuesta del servidor');
    report.flush(null);
  });

  it('includes the page and stays within the limits the backend accepts', () => {
    TestBed.inject(ErroresService).reportar({ accion: 'a'.repeat(999), estado: null, detalle: 'd'.repeat(9999) });
    const report = mock.expectOne(`${api}/errores`);
    const { accion, detalle, pagina } = report.request.body;
    expect([accion.length, detalle.length]).toEqual([300, 3000]);
    expect(pagina).toBe(location.pathname);
    report.flush(null);
  });

  it('does not report normal answers, 500s already emailed, or other sites', () => {
    for (const status of [401, 409, 429, 500]) fail(status);
    http.get('https://otro.cl/x').subscribe({ error: () => undefined });
    mock.expectOne('https://otro.cl/x').flush(null, { status: 404, statusText: 'x' });
    mock.expectNone(`${api}/errores`);
  });

  it('a failed report does not trigger another one', () => {
    fail(404);
    mock.expectOne(`${api}/errores`).flush(null, { status: 503, statusText: 'x' });
    mock.expectNone(`${api}/errores`);
  });

  it('reports page crashes but not failed requests again', () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const handler = TestBed.inject(ErrorHandler);
    handler.handleError(new HttpErrorResponse({ status: 404 }));
    mock.expectNone(`${api}/errores`);
    handler.handleError(new Error('se rompió'));
    const report = mock.expectOne(`${api}/errores`);
    expect(report.request.body.detalle).toContain('se rompió');
    report.flush(null);
  });
});

describe('Error reporting setup', () => {
  it('is connected in the real app config', () => {
    TestBed.configureTestingModule({ providers: [...appConfig.providers, provideHttpClientTesting()] });
    const mock = TestBed.inject(HttpTestingController);
    expect(TestBed.inject(ErrorHandler)).toBeInstanceOf(AppErrorHandler);

    TestBed.inject(HttpClient).get(`${api}/admin/opiniones`).subscribe({ error: () => undefined });
    mock.expectOne(`${api}/admin/opiniones`).flush(null, { status: 404, statusText: 'x' });
    mock.expectOne(`${api}/errores`).flush(null);
    mock.verify();
  });

  it('sends nothing while the site is being built on the server', () => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting(), { provide: PLATFORM_ID, useValue: 'server' }],
    });
    TestBed.inject(ErroresService).reportar({ accion: 'x', estado: null, detalle: '' });
    TestBed.inject(HttpTestingController).expectNone(`${api}/errores`);
  });
});
