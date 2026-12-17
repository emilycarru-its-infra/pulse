import { Version } from "@microsoft/sp-core-library";
import { BaseClientSideWebPart } from "@microsoft/sp-webpart-base";
import { mount, settings } from "./generated/ui";

// The list is drawn in the page itself, not in an iframe, and is read with the token of the
// person already signed in to SharePoint, so there is no second sign-in.
export default class ServiceStatusWebPart extends BaseClientSideWebPart<Record<string, never>> {
  private _stop: (() => void) | undefined;

  public render(): void {
    if (this._stop) return;
    const shadow = this.domElement.shadowRoot || this.domElement.attachShadow({ mode: "open" });
    this._stop = mount(shadow, async (): Promise<Response> => {
      const provider = await this.context.aadTokenProviderFactory.getTokenProvider();
      const token = await provider.getToken(settings.resource);
      return fetch(settings.endpoint, { method: "POST", body: token, credentials: "omit", cache: "no-store" });
    });
  }

  protected onDispose(): void {
    if (this._stop) this._stop();
    this._stop = undefined;
  }

  protected get dataVersion(): Version {
    return Version.parse("1.0");
  }
}
