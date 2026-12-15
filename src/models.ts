export type Product={offer_id:string;title:string;price?:string;source?:string;offer_url?:string;image_url?:string;detail_images?:string[];description?:string;attributes?:Record<string,string>[];skus?:Record<string,string>[];measurements?:Record<string,string>[];category_name?:string};
export type Category={id:number;name:string;keyword:string;default_pages:number;default_delay:number;description:string};
export type CollectionRun={run_id:string;category_name?:string;keyword?:string;product_count:number;started_at:string};
export type Page<T>={items:T[];total:number;page_size?:number};
export type ApiResponse<T>={code:number;msg?:string;data:T};
