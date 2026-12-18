// Defaults belong to the current exercise; never borrow another movement's load.
export function newSet(previous) {
  return previous ? {...previous} : {weight_kg:0,reps:8,warmup:false};
}

export function duplicateSet(sets,index) {
  return [...sets.slice(0,index+1),newSet(sets[index]),...sets.slice(index+1)];
}
